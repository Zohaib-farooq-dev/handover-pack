"""One thin client over any OpenAI-compatible gateway.

Only the common subset is used (chat.completions, json_schema response_format, tools with
tool_choice=auto, no temperature) so Anthropic's compatibility layer and LiteLLM behave the same.
"""
import json
import re
from typing import Any, Awaitable, Callable

from openai import APIConnectionError, APIError, APIStatusError, APITimeoutError, AsyncOpenAI, RateLimitError
from pydantic import BaseModel, ValidationError

import httpx

from . import config


class LLMError(RuntimeError):
    pass


_client: AsyncOpenAI | None = None


def client() -> AsyncOpenAI:
    global _client
    if _client is None:
        if not config.llm_configured():
            raise LLMError("LLM gateway not configured: set LITELLM_BASE_URL, LITELLM_API_KEY, LITELLM_MODEL.")
        _client = AsyncOpenAI(
            base_url=config.LLM_BASE_URL,
            api_key=config.LLM_API_KEY,
            timeout=config.LLM_TIMEOUT_S,
            max_retries=3,  # the SDK retries connection errors, timeouts, 429 and 5xx with backoff
            default_headers=config.LLM_HEADERS,
        )
    return _client


def strict_schema(model: type[BaseModel]) -> dict:
    """Pydantic schema -> strict JSON schema (every property required, no extras, no titles/defaults).

    `properties` and `$defs` are maps keyed by field or model names, so their keys are never schema keywords
    and must not be touched (a field called `title` is a field, not a title)."""
    schema = model.model_json_schema()

    def walk(node: Any, keyed_map: bool = False) -> None:
        if isinstance(node, dict):
            if not keyed_map:
                node.pop("title", None)
                node.pop("default", None)
                if node.get("type") == "object" and "properties" in node:
                    node["additionalProperties"] = False
                    node["required"] = list(node["properties"].keys())
            for key, value in node.items():
                walk(value, keyed_map=(not keyed_map and key in ("properties", "$defs")))
        elif isinstance(node, list):
            for value in node:
                walk(value)

    walk(schema)
    return schema


def parse_json(text: str) -> Any:
    """Tolerant parse: strips code fences, then falls back to the outermost {...}."""
    text = text.strip()
    text = re.sub(r"^```(?:json)?\s*|\s*```$", "", text)
    try:
        return json.loads(text)
    except json.JSONDecodeError:
        start, end = text.find("{"), text.rfind("}")
        if start >= 0 and end > start:
            return json.loads(text[start : end + 1])
        raise


class Usage:
    """Token tally for one run; also enforces the per-run budget."""

    def __init__(self) -> None:
        self.prompt = 0
        self.completion = 0
        self.calls = 0
        self.log: list[tuple[str, int, int]] = []  # (label, prompt, completion) per call

    def add(self, response: Any, label: str = "") -> None:
        usage = getattr(response, "usage", None)
        p, c = (usage.prompt_tokens or 0, usage.completion_tokens or 0) if usage else (0, 0)
        self.prompt += p
        self.completion += c
        self.calls += 1
        self.log.append((label, p, c))
        if self.prompt + self.completion > config.MAX_TOKENS_PER_RUN:
            raise LLMError(f"This run used more than its token budget ({config.MAX_TOKENS_PER_RUN // 1000}k). Lower the number of changes and run again.")

    def for_agent(self, agent: str) -> dict:
        """Tally of the calls labelled with this agent (labels are "<agent>" or "<agent> ...")."""
        mine = [(p, c) for label, p, c in self.log if label == agent or label.startswith(agent + " ")]
        return {"agent": agent, "prompt": sum(p for p, _ in mine), "completion": sum(c for _, c in mine), "calls": len(mine)}


async def key_budget() -> dict | None:
    """What the gateway key has left, from LiteLLM's /key/info (spend and max_budget). None where the gateway has no such endpoint
    or the key has no budget set, so the check simply does not apply."""
    if not (config.LLM_BASE_URL and config.LLM_API_KEY):
        return None
    base = config.LLM_BASE_URL.rstrip("/")
    base = base[:-3] if base.endswith("/v1") else base
    try:
        async with httpx.AsyncClient(timeout=10) as http:
            r = await http.get(f"{base}/key/info", headers={"Authorization": f"Bearer {config.LLM_API_KEY}"})
        if r.status_code != 200:
            return None
        info = r.json().get("info") or {}
        if info.get("max_budget") is None:
            return None
        spend, max_budget = float(info.get("spend") or 0), float(info["max_budget"])
        return {"spend": round(spend, 2), "max_budget": max_budget, "left": round(max_budget - spend, 2)}
    except Exception:
        return None


async def chat(messages: list[dict], usage: Usage, label: str = "", model: str = "", effort: str = "", **kwargs: Any) -> Any:
    kwargs.setdefault("max_tokens", config.LLM_MAX_TOKENS)  # thinking tokens count against this on Claude 5 models
    if effort or config.LLM_EFFORT:
        kwargs["reasoning_effort"] = effort or config.LLM_EFFORT  # OpenAI-compatible knob; LiteLLM maps it to the model's effort
    try:
        response = await client().chat.completions.create(model=model or config.LLM_MODEL, messages=messages, **kwargs)
    except APITimeoutError as e:
        raise LLMError(f"The model did not answer within {config.LLM_TIMEOUT_S:.0f} seconds, even after retries. The gateway is slow; run again with fewer changes.") from e
    except RateLimitError as e:
        raise LLMError("The model gateway is rate limited or its budget is used up. Wait a minute and run again.") from e
    except APIStatusError as e:
        raise LLMError(f"The model gateway returned {e.status_code}: {str(e)[:200]}") from e
    except (APIConnectionError, APIError) as e:
        raise LLMError("The model gateway could not be reached after retries. Check the network and run again.") from e
    usage.add(response, label)
    if not response.choices:
        raise LLMError("LLM returned no choices.")
    if response.choices[0].finish_reason == "length":
        raise LLMError(f"LLM output was cut off at {kwargs['max_tokens']} tokens; raise LLM_MAX_TOKENS or lower the batch size.")
    return response


async def structured(system: str, user: str, model_cls: type[BaseModel], usage: Usage, label: str = "", model: str = "", effort: str = "") -> BaseModel:
    """JSON-schema constrained call, validated with pydantic; one repair retry on bad JSON."""
    messages = [{"role": "system", "content": system}, {"role": "user", "content": user}]
    response_format = {
        "type": "json_schema",
        "json_schema": {"name": model_cls.__name__, "strict": True, "schema": strict_schema(model_cls)},
    }
    last_error: Exception | None = None
    for _ in range(2):
        response = await chat(messages, usage, label, model=model, effort=effort, response_format=response_format)
        text = response.choices[0].message.content or ""
        try:
            return model_cls.model_validate(parse_json(text))
        except (ValueError, ValidationError) as e:
            last_error = e
            messages += [
                {"role": "assistant", "content": text},
                {"role": "user", "content": f"That JSON was invalid: {str(e)[:800]}. Return only valid JSON for the schema."},
            ]
    raise LLMError(f"{label or model_cls.__name__}: model returned invalid JSON twice: {str(last_error)[:300]}")


ToolImpl = Callable[..., Awaitable[Any]]


async def with_tools(
    system: str,
    user: str,
    tools: list[dict],
    impls: dict[str, ToolImpl],
    submit_model: type[BaseModel],
    usage: Usage,
    on_tool: Callable[[str, dict], None] | None = None,
    max_rounds: int = 8,
    label: str = "",
) -> BaseModel:
    """Tool loop (tool_choice=auto). The model finishes by calling `submit` with the final JSON."""
    submit_tool = {
        "type": "function",
        "function": {
            "name": "submit",
            "description": "Submit the final result. Call exactly once when done.",
            "parameters": strict_schema(submit_model),
        },
    }
    messages = [{"role": "system", "content": system}, {"role": "user", "content": user}]
    for _ in range(max_rounds):
        response = await chat(messages, usage, label, tools=tools + [submit_tool], tool_choice="auto")
        message = response.choices[0].message
        calls = message.tool_calls or []
        messages.append(
            {
                "role": "assistant",
                "content": message.content or "",
                "tool_calls": [
                    {"id": c.id, "type": "function", "function": {"name": c.function.name, "arguments": c.function.arguments}}
                    for c in calls
                ],
            }
        )
        if not calls:
            messages.append({"role": "user", "content": "Call the submit tool now with the final result."})
            continue
        result: BaseModel | None = None
        for call in calls:
            name = call.function.name
            try:
                args = parse_json(call.function.arguments or "{}")
            except ValueError as e:
                messages.append({"role": "tool", "tool_call_id": call.id, "content": f"error: arguments were not valid JSON ({e})"})
                continue
            if name == "submit":
                try:
                    result = submit_model.model_validate(args)
                    messages.append({"role": "tool", "tool_call_id": call.id, "content": "accepted"})
                except ValidationError as e:
                    messages.append({"role": "tool", "tool_call_id": call.id, "content": f"rejected: {str(e)[:800]}"})
                continue
            if on_tool:
                on_tool(name, args)
            impl = impls.get(name)
            if impl is None:
                messages.append({"role": "tool", "tool_call_id": call.id, "content": f"error: unknown tool {name}"})
                continue
            try:
                output = await impl(**args)
            except Exception as e:  # tool failures are data for the model, not crashes
                output = {"error": str(e)[:300]}
            messages.append({"role": "tool", "tool_call_id": call.id, "content": json.dumps(output, default=str)[:12000]})
        if result is not None:
            return result
    raise LLMError(f"{label or submit_model.__name__}: model did not submit a valid result within {max_rounds} rounds")
