"""Handover Pack: FastAPI entrypoint. One page, three JSON endpoints, one SSE stream."""
import asyncio
import html
import json
import re
import time
import traceback
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import AsyncIterator, Literal

from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import HTMLResponse, RedirectResponse, StreamingResponse
from fastapi.middleware.gzip import GZipMiddleware
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

from handover.agents import AGENTS, GRAPH, Ctx, counter_offer, grade_quiz, hr_brief, write_handover
from handover import analysis, mail, packs, queue
from handover.llm import LLMError, Usage, key_budget
from handover.store import Store, new_id, new_key
from handover import config
from handover.github import GitHub, GitHubError, check_login, parse_repo
from handover.tickets import Jira

app = FastAPI(title="Handover Pack", docs_url=None, redoc_url=None)
app.add_middleware(GZipMiddleware, minimum_size=1000)  # stored packs are hundreds of kilobytes of JSON; this is built in, no dependency
ROOT = Path(__file__).parent
PUBLIC_KEYS = {"mode", "refs", "ownership", "decisions", "risks", "handover", "review", "coach", "open_work", "errors", "usage", "revisions"}


def slim_items(items: list[dict]) -> list[dict]:
    """What the evidence verifier needs later, without the diffs."""
    return [{"ref": i["ref"], "sha": i.get("sha"), "title": i["title"], "date": i["date"], "kind": i["kind"], "files": [{"path": f["path"]} for f in i["files"]]} for i in items]


def links_for(record: dict) -> dict:
    return {role: f"/run?pack={record['id']}&key={key}" for role, key in record["keys"].items()}


def base_url(request: Request) -> str:
    return config.APP_URL or str(request.base_url).rstrip("/")


def who(record: dict) -> str:
    return record["leaver"].get("name") or record["leaver"]["login"]


def link_to(record: dict, role: str, base: str) -> str:
    return f"{base}{links_for(record)[role]}"


def share_mail(record: dict, role: str, base: str) -> tuple[str, str]:
    """The email each person gets with their link. Plain text, written for that reader."""
    name, repo, link = who(record), record["repo"]["full_name"], link_to(record, role, base)
    pack = record["pack"]
    nq = len((pack.get("review") or {}).get("exit_questions", []))
    nd = len([d for d in (pack.get("decisions") or {}).get("decisions", []) if d["confidence"] != "confirmed"])
    n_items = (pack.get("ownership") or {}).get("counts", {}).get("read") or (pack.get("ownership") or {}).get("counts", {}).get("items") or 0
    unit = "pull requests" if pack.get("mode", "pr") == "pr" else "commits"
    if role == "lead":
        return (f"Your handover pack: {name} leaving {repo}",
                f"This pack is yours for 60 days:\n{link}\n\nYou will get an email here when {name} answers the questions and when the incoming engineer takes the quiz. "
                f"Share the other links from the Share button; they are never shown on screen.\n")
    if role == "leaver":
        return (f"{repo}: a few questions before you go",
                f"Hi {name},\n\nYour team lead ran Handover Pack over your merged changes in {repo}. The handover is written, but {nq} question{'s' if nq != 1 else ''} came up "
                f"whose answers are in nobody's pull request, commit or ticket, only in your head, and {nd} decision{'s' if nd != 1 else ''} ha{'ve' if nd != 1 else 's'} no written reason.\n\n"
                f"Please answer what you can here, about ten minutes:\n{link}\n\nYour answers go straight into the handover for whoever takes over. "
                f"The HR questions tab on the same page is read by HR only, never by your lead.\n")
    if role == "newcomer":
        return (f"Taking over {repo} from {name}: your handover",
                f"Hi,\n\nYou are taking over {repo} from {name}. This page has the handover written from their changes, the decisions behind the code, "
                f"a first-week plan and a short self-check quiz:\n{link}\n\nRead first, then take the quiz from memory. The Quiz Grader checks your answers against the handover, "
                f"and your team lead sees the result.\n")
    if role == "director":
        return (f"Handover pack: {name} leaving {repo}",
                f"{name} is leaving {repo}. The team lead ran Handover Pack over their {n_items} merged {unit}: what they owned alone, what breaks first, "
                f"the decisions nobody wrote down, and what to ask before they go.\n\n{link}\n\nYou will get an email here when {name} answers the questions and when the incoming engineer takes the quiz.\n")
    raise ValueError(role)


def hr_mail(record: dict, base: str) -> tuple[str, str]:
    name, repo, brief = who(record), record["repo"]["full_name"], record["pack"]["hr"]
    r = (record["pack"].get("ownership") or {}).get("replacement") or {}
    answered = len(record["answers"].get("hr") or {})
    skills = ", ".join(s["name"] for s in brief.get("skills", []) if s["level"] == "must")[:160]
    return (f"Replacement brief: {name} is leaving {repo}",
            f"{name} is leaving {repo}. The team lead ran Handover Pack over their work and shared the replacement brief with you.\n\n"
            f"Role to hire: {brief['role_title']}, {brief['seniority']} level. Must-have skills: {skills or 'see the brief'}. "
            f"Replacement difficulty from the repository history: {r.get('level', 'unknown')}.\n\n"
            f"Open the brief: {link_to(record, 'hr', base)}\n\nIt has the job description, interview questions, {name}'s answers to HR's three exit questions "
            f"({f'{answered} answered so far' if answered else 'you will get an email when they answer'}) and a counter-offer analysis you can run with the pay figures. "
            f"Nobody but HR sees this page.\n")


async def notify(record: dict, base: str, subject: str, text: str) -> None:
    """The lead and the directors, each with their own link appended."""
    for role, email in packs.notify_list(record):
        await mail.send(email, subject, f"{text}\nOpen the pack: {link_to(record, role, base)}\n")


async def load_record(store: Store, pack_id: str, key: str, roles: tuple[str, ...]) -> tuple[dict, str]:
    if not store.enabled:
        raise HTTPException(status_code=404, detail="This service does not store packs.")
    record = await store.get(f"pack:{pack_id}")
    role = packs.role_for(record, key) if record else None
    if not record or role not in roles:
        raise HTTPException(status_code=404, detail="No pack at this link. It may have expired, or the link is not complete.")
    return record, role


from fastapi.responses import JSONResponse


@app.exception_handler(Exception)
async def plain_failure(request: Request, exc: Exception):
    """Any unexpected failure on a JSON endpoint reaches the person as one plain sentence; the trace goes to the log."""
    traceback.print_exc()
    return JSONResponse(status_code=500, content={"detail": "Something went wrong on our side. Nothing was lost; try again in a moment."})


@app.middleware("http")
async def security_headers(request: Request, call_next):
    response = await call_next(request)
    response.headers["X-Content-Type-Options"] = "nosniff"
    if request.url.path.startswith("/static/") or request.url.path == "/":
        response.headers["Cache-Control"] = "no-cache"  # revalidate by ETag on every load, so a deploy is never hidden by a stale browser cache
    response.headers["Referrer-Policy"] = "no-referrer"
    response.headers["X-Frame-Options"] = "DENY"
    response.headers["Content-Security-Policy"] = (
        "default-src 'self'; style-src 'self' https://fonts.googleapis.com; font-src https://fonts.gstatic.com; "
        "img-src 'self' https://avatars.githubusercontent.com data:; connect-src 'self'; script-src 'self'"
    )
    return response


LANDING = (ROOT / "static" / "landing.html").read_text(encoding="utf-8").replace("{{GRAPH}}", (ROOT / "static" / "graph.svg.html").read_text(encoding="utf-8"))
NUMBERS_CACHE: dict = {}


async def example_numbers() -> str:
    """Four numbers from the example pack for the landing, read once per process. Empty when there is no example."""
    if "html" in NUMBERS_CACHE:
        return NUMBERS_CACHE["html"]
    m = re.search(r"pack=([A-Za-z0-9_-]+)", config.DEMO_PACK_URL)
    record = None
    if m:
        store = Store()
        try:
            record = await store.get(f"pack:{m.group(1)}") if store.enabled else None
        except Exception:
            record = None
        finally:
            await store.close()
    if not record:
        return ""
    p = record["pack"]
    own, risks, review = p.get("ownership") or {}, p.get("risks") or {}, p.get("review") or {}
    nums = [(len((risks.get("bus_factor") or {}).get("areas_at_risk", [])), "areas with <b>bus factor 1</b>"), (len(own.get("sole_owned", [])), "files <b>only the leaver</b> touched"),
            (sum(1 for r in risks.get("risks", []) if r.get("severity") == "high"), "risks rated <b>high</b>"), (len(review.get("exit_questions", [])), "questions to ask <b>before the last day</b>")]
    counts = own.get("counts") or {}
    read, unit = counts.get("read") or counts.get("items") or 0, "pull requests" if p.get("mode", "pr") == "pr" else "commits"
    boxes = "".join(f'<div class="stat"><b>{n}</b><span>{label}</span></div>' for n, label in nums)  # labels are our own text
    NUMBERS_CACHE["html"] = (f'<aside class="hero-numbers"><div class="stats">{boxes}</div>'
                             f'<p class="cap">From the example pack: {html.escape(record["repo"]["name"])}, {read} {unit} read, made-up data.</p></aside>')
    return NUMBERS_CACHE["html"]


async def with_keepalive(source, every: float = 15.0):
    """Yields the source's items, and None whenever the source has been quiet for `every` seconds (a model call can take 40 s without a byte)."""
    it = source.__aiter__()
    pending = asyncio.ensure_future(it.__anext__())
    try:
        while True:
            done, _ = await asyncio.wait({pending}, timeout=every)
            if not done:
                yield None
                continue
            try:
                item = pending.result()
            except StopAsyncIteration:
                return
            yield item
            pending = asyncio.ensure_future(it.__anext__())
    finally:
        pending.cancel()


def limits_sentence() -> str:
    h, d = config.RUN_LIMIT_HOUR, config.RUN_LIMIT_DAY
    if not (h or d):
        return ""
    word = lambda n: WORDS.get(n, str(n)).lower() + (" handover" if n == 1 else " handovers")
    parts = ([word(h) + " an hour"] if h else []) + ([(WORDS.get(d, str(d)).lower() if h else word(d)) + " a day"] if d else [])
    return " Shared model budget: " + ", ".join(parts) + ", for everyone together."


@app.get("/", include_in_schema=False)
async def landing(request: Request):
    """The first screen: what this is, how it works, where a finished result is. Links made before the workbench moved to /run still open."""
    if request.query_params.get("pack"):
        return RedirectResponse(url=f"/run?{request.url.query}", status_code=307)
    numbers = await example_numbers()
    page = (LANDING.replace("{{DEMO}}", html.escape(config.DEMO_PACK_URL or "/run", quote=True)).replace("{{DEMO_HIDDEN}}", "" if config.DEMO_PACK_URL else "hidden")
            .replace("{{LIMITS}}", limits_sentence()).replace("{{NUMBERS}}", numbers).replace('<div class="hero">', '<div class="hero with-numbers">' if numbers else '<div class="hero">'))
    return HTMLResponse(page)


@app.get("/run", include_in_schema=False)
async def workbench():
    """The tool, with its intro data (example link, limits, cap) in a body attribute: escaped JSON, read by ui.js, no inline script."""
    page = (ROOT / "static" / "index.html").read_text(encoding="utf-8")
    data = html.escape(json.dumps(await intro(), separators=(",", ":")), quote=True)
    return HTMLResponse(page.replace("<body>", f"<body data-intro=\"{data}\">", 1))


@app.get("/api/intro")
async def intro():
    """What the workbench needs at once: the example link (for the limit toast), the cap, whether packs are stored."""
    return {"demo": config.DEMO_PACK_URL, "max_items": config.MAX_ITEMS, "store": bool(config.UPSTASH_URL and config.UPSTASH_TOKEN)}


@app.get("/api/health")
async def health():
    """Live check of the two external credentials, cached for ten minutes so page loads stay cheap."""
    now = time.time()
    if now - HEALTH_CACHE.get("at", 0) > 0:  # fresh on every page load; the GitHub call is free and the page does not wait for it
        gh = GitHub()
        try:
            q = await gh.quota()
            github = {"ok": True, "remaining": q["remaining"], "reset_in_minutes": q["reset_in_minutes"], "token_expires": q["token_expires"]}
        except GitHubError as e:
            github = {"ok": False, "error": str(e)}
        finally:
            await gh.close()
        jira = Jira()
        try:
            jira_state = {"configured": jira.enabled, "ok": await jira.check()} if jira.enabled else {"configured": False, "ok": None}
        finally:
            await jira.close()
        HEALTH_CACHE.update({"at": now, "github": github, "jira": jira_state})
    return {"llm": config.llm_configured(), "model": config.LLM_MODEL or None, "github": HEALTH_CACHE["github"], "jira": HEALTH_CACHE["jira"],
            "store": bool(config.UPSTASH_URL and config.UPSTASH_TOKEN), "mail": config.mail_configured()}


HEALTH_CACHE: dict = {}
RUN_CALLS_NEEDED = 300  # a run on a busy repo uses about 200 GitHub calls; refuse to start when the hour cannot cover it


def quota_message(q: dict, needed: int) -> str | None:
    if q["remaining"] >= needed:
        return None
    return (f"GitHub allows this service {q['limit']} calls an hour and only {q['remaining']} are left; a run needs about {needed}. "
            f"It resets in {q['reset_in_minutes']} minute{'s' if q['reset_in_minutes'] != 1 else ''}. Try again then.")


class InitRequest(BaseModel):
    repo: str = Field(min_length=3, max_length=200)


@app.post("/api/init")
async def init(body: InitRequest):
    gh = GitHub()
    try:
        owner, name = parse_repo(body.repo)
        blocked = quota_message(await gh.quota(), 20)
        if blocked:
            raise HTTPException(status_code=429, detail=blocked)
        repo = await gh.repo(owner, name)
        contributors = await gh.contributors(owner, name)
        return {"repo": repo, "contributors": contributors}
    except GitHubError as e:
        raise HTTPException(status_code=400, detail=str(e))
    finally:
        await gh.close()


class QuizRequest(BaseModel):
    repo: dict
    leaver: dict
    quiz: list[dict] = Field(max_length=10)
    answers: list[str] = Field(max_length=10)
    sections: list[dict] = Field(max_length=12)


@app.post("/api/quiz")
async def quiz(body: QuizRequest):
    if len(body.answers) != len(body.quiz) or any(len(a) > 2000 for a in body.answers):
        raise HTTPException(status_code=422, detail="One answer per question, up to 2000 characters each.")
    if not config.llm_configured():
        raise HTTPException(status_code=503, detail="LLM gateway is not configured on the server.")
    usage = Usage()
    try:
        async with asyncio.timeout(config.LLM_TIMEOUT_S + 10):
            result = await grade_quiz(body.repo, body.leaver, body.quiz, body.answers, body.sections, usage)
    except (LLMError, TimeoutError) as e:
        raise HTTPException(status_code=502, detail=str(e) or "The grader timed out.")
    return {**result, "usage": {"agent": "grader", "prompt": usage.prompt, "completion": usage.completion, "calls": usage.calls}}


class RunRequest(BaseModel):
    repo: str = Field(min_length=3, max_length=200)
    leaver: str = Field(min_length=1, max_length=40)
    max_items: int = Field(default=10, ge=5, le=config.MAX_ITEMS)


PKT = timezone(timedelta(hours=5))
WORDS = {1: "One", 2: "Two", 3: "Three", 4: "Four", 5: "Five", 6: "Six", 7: "Seven", 8: "Eight", 9: "Nine", 10: "Ten"}


def limit_text(count: int, when: str, daily: bool) -> str:
    if daily:
        return f"Today's handovers have all run. The next one can start {when}; the example pack is open to read until then."
    return f"{WORDS.get(count, str(count))} handover{'s have' if count != 1 else ' has'} already run this hour. The next one can start at {when}; the example pack is open to read until then."


async def run_budget(store: Store) -> "LimitReached | None":
    """So many runs an hour and a day, counted across everyone, so a public demo keeps its model budget. Off unless the limits are set."""
    if not (store.enabled and (config.RUN_LIMIT_HOUR or config.RUN_LIMIT_DAY)):
        return None
    now = datetime.now(PKT)
    hour_key, day_key = f"runs:{now:%Y%m%d%H}", f"runs:{now:%Y%m%d}"
    day_limit = config.RUN_LIMIT_DAY
    hour, _, day, _ = await store.pipeline(["INCR", hour_key], ["EXPIRE", hour_key, "3600"], ["INCR", day_key], ["EXPIRE", day_key, "86400"])
    hour, day = int(hour), int(day)
    over_day = bool(day_limit) and day > day_limit
    over_hour = bool(config.RUN_LIMIT_HOUR) and hour > config.RUN_LIMIT_HOUR
    if not (over_day or over_hour):
        return None
    if over_day:
        nxt = (now + timedelta(days=1)).replace(hour=0, minute=0, second=0, microsecond=0)
        when = "tomorrow at " + nxt.strftime("%I:%M %p").lstrip("0").lower() + " PKT"
    else:
        nxt = now.replace(minute=0, second=0, microsecond=0) + timedelta(hours=1)
        when = nxt.strftime("%I:%M %p").lstrip("0").lower() + " PKT"
    first = (over_day and day == day_limit + 1) or (not over_day and hour == config.RUN_LIMIT_HOUR + 1)
    note = None
    if first:  # one email per limit crossing; no pack, repo or person in it. Sent after the browser has its answer, so a slow mail call never delays it.
        n = day_limit if over_day else config.RUN_LIMIT_HOUR
        note = ("Handover Pack: limit reached",
                        f"Handover Pack has run {WORDS.get(n, str(n)).lower()} handovers {'today' if over_day else 'this hour'}, its {'daily' if over_day else 'hourly'} limit, "
                        f"and turned the next one away at {now.strftime('%I:%M %p').lstrip('0').lower()} PKT. The next run can start {when}. "
                        f"Today so far: {min(day - 1, day_limit or day - 1)}{f' of {day_limit}' if day_limit else ''}.\n")
    return LimitReached(limit_text(min(hour - 1, config.RUN_LIMIT_HOUR or hour - 1), when, over_day), note)


class LimitReached(RuntimeError):
    def __init__(self, text: str, note: tuple[str, str] | None = None) -> None:
        super().__init__(text)
        self.note = note


def sse(event: dict) -> str:
    return f"data: {json.dumps(event, default=str)}\n\n"


async def run_stream(body: RunRequest) -> AsyncIterator[str]:
    gh, jira, store = GitHub(), Jira(), Store()
    ctx = Ctx(gh, jira)
    pack: dict = {"errors": [], "usage": []}
    internal: dict = {"items": [], "tickets": {}}
    try:
        if not config.llm_configured():
            raise RuntimeError("LLM gateway is not configured on the server (LITELLM_* variables).")
        owner, name = parse_repo(body.repo)
        login = check_login(body.leaver)
        blocked = quota_message(await gh.quota(), RUN_CALLS_NEEDED)
        if blocked:
            raise RuntimeError(blocked)
        paused = await run_budget(store)
        if paused:
            raise paused
        budget = await key_budget()  # like the GitHub quota: do not start what cannot finish
        if budget and budget["left"] < config.RUN_COST_ESTIMATE:
            raise LimitReached(f"This demo's model budget is used up (${budget['left']:.2f} left of ${budget['max_budget']:.0f}). The example pack is open to read.",
                               ("Handover Pack: model budget used up", f"The gateway key has ${budget['left']:.2f} left of ${budget['max_budget']:.0f}; runs are refused until it is topped up.\n"))
        repo = await gh.repo(owner, name)
        leaver = {"login": login, "name": await gh.display_name(login)}
        yield sse({"type": "hello", "repo": repo, "leaver": leaver, "agents": AGENTS, "model": config.LLM_MODEL})
        state = {"repo": repo, "leaver": leaver, "max_items": body.max_items, "revisions": 0, "errors": [], "usage": []}
        async with asyncio.timeout(config.RUN_TIMEOUT_S):
            async for got in with_keepalive(GRAPH.astream(state, config={"configurable": {"ctx": ctx}}, stream_mode=["custom", "updates"])):
                if got is None:
                    yield ": keepalive\n\n"  # a comment frame: the browser ignores it, the connection never sits idle during a long model call
                    continue
                mode, chunk = got
                if mode == "custom":
                    payload = dict(chunk)
                    payload["kind"] = payload.pop("type")
                    yield sse({"type": "event", **payload})
                    continue
                for node, delta in chunk.items():
                    if not delta:
                        continue
                    if delta.get("items"):
                        internal["items"] = slim_items(delta["items"])
                    if delta.get("tickets"):
                        internal["tickets"].update(delta["tickets"])
                    public = {k: v for k, v in delta.items() if k in PUBLIC_KEYS}
                    for key, value in public.items():
                        if key in ("errors", "usage"):
                            pack[key].extend(value)
                        else:
                            pack[key] = value
                    if public:
                        yield sse({"type": "update", "node": node, "data": public})
        saved = None
        if store.enabled and pack.get("handover"):
            record = {"id": new_id(), "created": datetime.now(timezone.utc).isoformat(), "repo": repo, "leaver": leaver, "version": 1, "model": config.LLM_MODEL, "calls": {"github": gh.calls, "jira": jira.calls},
                      "pack": pack, "internal": internal, "keys": {role: new_key() for role in packs.ROLES},
                      "answers": {"questions": {}, "decisions": {}, "submitted_at": None}, "quiz": None, "emails": {"lead": None, "director": [], "hr": None}}
            try:
                await store.set(f"pack:{record['id']}", record)
                saved = {"id": record["id"], "key": record["keys"]["lead"]}  # links are never shown; the lead's tab needs its own key to share
            except Exception as e:  # storage is optional: a failed save must not cost the run
                traceback.print_exc()
                pack["errors"].append({"agent": "store", "error": f"The pack could not be saved for sharing: {str(e)[:120]}"})
        yield sse({"type": "end", "pack": pack, "saved": saved, "github_calls": gh.calls, "jira_calls": jira.calls, "tokens": {"prompt": ctx.usage.prompt, "completion": ctx.usage.completion, "calls": ctx.usage.calls}})
    except TimeoutError:
        yield sse({"type": "error", "timeout": True, "seconds": config.RUN_TIMEOUT_S, "error": f"Stopped after {config.RUN_TIMEOUT_S:.0f} seconds, the most one request may take on Vercel.", "pack": pack})
    except LimitReached as e:
        yield sse({"type": "error", "error": str(e), "limit": True, "pack": pack})
        if e.note:
            await mail.send(config.AUTHOR_EMAIL, *e.note)
    except (GitHubError, RuntimeError) as e:
        yield sse({"type": "error", "error": str(e), "pack": pack})
    except Exception as e:  # last resort: never leak a stack trace to the browser
        traceback.print_exc()
        yield sse({"type": "error", "error": "Something went wrong on our side, not with the repository. Nothing is kept from this attempt; run again in a moment.", "pack": pack})
    finally:
        await gh.close()
        await jira.close()
        await store.close()


@app.get("/api/pack/{pack_id}")
async def get_pack(pack_id: str, key: str = ""):
    """A stored pack, filtered for the role the key grants. The link is the role."""
    store = Store()
    try:
        record, role = await load_record(store, pack_id, key, packs.ROLES)
        view = packs.view(record, role)
        if role in ("lead", "director"):
            view["agents"] = [a for a in AGENTS if not a.get("hidden")]  # the rail shows the pipeline that made the pack
            view["calls"] = record.get("calls") or {}
        return view
    finally:
        await store.close()


class AnswersRequest(BaseModel):
    questions: dict[str, str] = Field(default_factory=dict)
    decisions: dict[str, str] = Field(default_factory=dict)
    hr: dict[str, str] = Field(default_factory=dict)


@app.post("/api/pack/{pack_id}/answers")
async def submit_answers(pack_id: str, body: AnswersRequest, request: Request, key: str = ""):
    """The leaver's answers: saved, folded into the decisions, then one Handover Writer pass so the newcomer reads the updated pack.
    HR's questions are kept apart and only HR hears about them."""
    if any(len(t) > 3000 for t in list(body.questions.values()) + list(body.decisions.values()) + list(body.hr.values())):
        raise HTTPException(status_code=422, detail="Answers are limited to 3000 characters each.")
    store, gh, jira = Store(), GitHub(), Jira()
    try:
        record, _ = await load_record(store, pack_id, key, ("leaver",))
        confirmed = packs.fold_answers(record, body.questions, body.decisions)
        now = datetime.now(timezone.utc).isoformat()
        if body.questions or body.decisions:
            record["answers"]["submitted_at"] = now
        hr_n = packs.fold_hr_answers(record, body.hr)
        if hr_n:
            record["answers"]["hr_submitted_at"] = now
        updated, problem = False, None
        notes = packs.answer_notes(record) if (body.questions or body.decisions) else []  # HR-only answers never touch the handover
        if notes and config.llm_configured():
            pack = record["pack"]
            state = {"repo": record["repo"], "leaver": record["leaver"], "mode": pack.get("mode", "pr"), "ownership": pack["ownership"], "decisions": pack.get("decisions"),
                     "risks": pack.get("risks"), "open_work": pack.get("open_work", []), "tickets": record["internal"]["tickets"], "items": record["internal"]["items"], "refs": pack.get("refs", {})}
            try:
                async with asyncio.timeout(config.LLM_TIMEOUT_S + 10):
                    pass_ctx = Ctx(gh, jira)
                    doc = await write_handover(state, pass_ctx, lambda *a, **k: None, notes, heading="THE LEAVER'S ANSWERS (fold each one into the document as a confirmed fact)")
                    record["pack"]["usage"] = (record["pack"].get("usage") or []) + [{"agent": "handover", "prompt": pass_ctx.usage.prompt, "completion": pass_ctx.usage.completion, "calls": pass_ctx.usage.calls, "pass": "answers"}]
                doc.pop("extra", None)
                doc["revised"] = True
                record["pack"]["handover"] = doc
                updated = True
            except (LLMError, TimeoutError, Exception) as e:  # answers are kept even when the rewrite fails
                traceback.print_exc()
                problem = str(e)[:200]
        record["version"] += 1
        await store.set(f"pack:{pack_id}", record)
        name, repo_name, base, emails = who(record), record["repo"]["full_name"], base_url(request), record.get("emails") or {}
        if body.questions or body.decisions:
            await notify(record, base, f"{name} answered the handover questions ({repo_name})",
                         f"{name} answered {len(body.questions)} technical question(s) and confirmed {confirmed} decision(s). "
                         f"{'The handover has been updated with the answers.' if updated else 'The answers are on the Ask before they go and Decisions tabs.'}\n")
        if hr_n and emails.get("hr") and record["pack"].get("hr"):
            await mail.send(emails["hr"], f"{name} answered HR's exit questions ({repo_name})",
                            f"{name} answered {hr_n} of HR's questions. Read them and run the counter-offer analysis:\n\n{link_to(record, 'hr', base)}\n")
        return {"ok": True, "confirmed": confirmed, "handover_updated": updated, "problem": problem, "version": record["version"]}
    finally:
        await store.close(); await gh.close(); await jira.close()


class PackQuizRequest(BaseModel):
    answers: list[str] = Field(max_length=10)


@app.post("/api/pack/{pack_id}/quiz")
async def pack_quiz(pack_id: str, body: PackQuizRequest, request: Request, key: str = ""):
    """The newcomer's quiz on a stored pack: graded, and the score kept for the lead."""
    store = Store()
    try:
        record, _ = await load_record(store, pack_id, key, ("newcomer", "lead"))
        quiz = (record["pack"].get("coach") or {}).get("quiz", [])
        if len(body.answers) != len(quiz) or any(len(a) > 2000 for a in body.answers):
            raise HTTPException(status_code=422, detail="One answer per question, up to 2000 characters each.")
        usage = Usage()
        try:
            async with asyncio.timeout(config.LLM_TIMEOUT_S + 10):
                result = await grade_quiz(record["repo"], record["leaver"], quiz, body.answers, record["pack"]["handover"]["sections"], usage)
        except (LLMError, TimeoutError) as e:
            raise HTTPException(status_code=502, detail=str(e) or "The grader timed out.")
        record["quiz"] = {"answers": body.answers, "grade": result, "at": datetime.now(timezone.utc).isoformat()}
        await store.set(f"pack:{pack_id}", record)
        counts = {v: sum(1 for x in result["verdicts"] if x["verdict"] == v) for v in ("correct", "partial", "missed")}
        await notify(record, base_url(request), f"The incoming engineer took the quiz ({record['repo']['full_name']})",
                     f"Score: {counts['correct']} correct, {counts['partial']} partial, {counts['missed']} missed. {result['summary']}\n"
                     f"Their answers and the grader's notes are on the First week tab.\n")
        return {**result, "usage": {"agent": "grader", "prompt": usage.prompt, "completion": usage.completion, "calls": usage.calls}}
    finally:
        await store.close()


async def make_brief(record: dict, store: Store, gh: GitHub, base: str) -> bool:
    """The HR Brief Writer runs once; the brief is stored; HR (if shared) gets the link by email. Returns whether it was built now."""
    if record["pack"].get("hr"):
        return False
    if not config.llm_configured():
        raise HTTPException(status_code=503, detail="LLM gateway is not configured on the server.")
    usage = Usage()
    try:
        async with asyncio.timeout(config.LLM_TIMEOUT_S + 10):
            languages = await gh.languages(record["repo"]["owner"], record["repo"]["name"])
            brief = await hr_brief(record, languages, usage)
    except (LLMError, TimeoutError) as e:
        raise HTTPException(status_code=502, detail=str(e) or "The HR Brief Writer timed out.")
    brief["at"] = datetime.now(timezone.utc).isoformat()
    brief["usage"] = {"prompt": usage.prompt, "completion": usage.completion, "calls": usage.calls}
    record["pack"]["hr"] = brief
    record["version"] += 1
    await store.set(f"pack:{record['id']}", record)
    if (record.get("emails") or {}).get("hr"):
        await mail.send(record["emails"]["hr"], *hr_mail(record, base))
    return True


@app.post("/api/pack/{pack_id}/hr")
async def build_hr(pack_id: str, request: Request):
    """Called by QStash after the lead shares with HR (header X-Pack-Token, derived per pack). No role key opens this, so nothing of it reaches the lead."""
    if not queue.token_ok(pack_id, request.headers.get("x-pack-token", "")):
        raise HTTPException(status_code=404, detail="No pack at this link.")
    store, gh = Store(), GitHub()
    try:
        if not store.enabled:
            raise HTTPException(status_code=404, detail="This service does not store packs.")
        record = await store.get(f"pack:{pack_id}")
        if not record:
            raise HTTPException(status_code=404, detail="No such pack.")
        return {"ok": True, "built": await make_brief(record, store, gh, base_url(request))}
    finally:
        await store.close(); await gh.close()


EMAIL_RE = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")


class ShareRequest(BaseModel):
    role: Literal["lead", "director", "leaver", "newcomer", "hr"]
    email: str = Field(min_length=3, max_length=200)
    me: str = Field(default="", max_length=200)  # the lead's own email, asked once


@app.post("/api/pack/{pack_id}/share")
async def share(pack_id: str, body: ShareRequest, request: Request, key: str = ""):
    """The only way a link leaves the server: by email, to one person, in one role. The lead's key alone may share.
    HR's share also starts the HR Brief Writer, through QStash so no browser has to wait; locally, where QStash cannot call back, inline."""
    if not config.mail_configured():
        raise HTTPException(status_code=503, detail="Email is not configured on the server (BREVO_API_KEY, MAIL_FROM).")
    email, me = body.email.strip(), body.me.strip()
    if not EMAIL_RE.match(email) or (me and not EMAIL_RE.match(me)):
        raise HTTPException(status_code=422, detail="That does not look like an email address.")
    store, gh = Store(), GitHub()
    try:
        record, _ = await load_record(store, pack_id, key, ("lead",))
        emails = record.setdefault("emails", {"lead": None, "director": [], "hr": None})
        if body.role == "lead":
            emails["lead"] = email
        elif me and not emails["lead"]:
            emails["lead"] = me
        if not emails["lead"]:
            raise HTTPException(status_code=422, detail="Your own email is needed first, for the updates.")
        base, queued = base_url(request), False
        if body.role == "hr":
            emails["hr"] = email
            await store.set(f"pack:{pack_id}", record)
            if record["pack"].get("hr"):
                sent = await mail.send(email, *hr_mail(record, base))
            else:
                queued = await queue.publish(f"{base}/api/pack/{pack_id}/hr", pack_id)
                sent = queued or await make_brief(record, store, gh, base)  # no QStash here (local): build it now, the lead waits a minute
            return {"ok": True, "sent": sent, "queued": queued}
        if body.role == "director" and email not in emails["director"]:
            emails["director"].append(email)
        await store.set(f"pack:{pack_id}", record)
        sent = await mail.send(email, *share_mail(record, body.role, base))
        if not sent:
            raise HTTPException(status_code=502, detail="The email could not be sent. Check the address and try again in a moment.")
        return {"ok": True, "sent": True, "queued": False}
    finally:
        await store.close(); await gh.close()


class CounterRequest(BaseModel):
    current: float = Field(ge=0)
    offer: float = Field(default=0, ge=0)
    band_max: float = Field(default=0, ge=0)


@app.post("/api/pack/{pack_id}/counter")
async def counter(pack_id: str, body: CounterRequest, key: str = ""):
    """HR's numbers go through the rule, then the Counter-offer Analyst explains the call. The numbers themselves are not stored."""
    store = Store()
    try:
        record, _ = await load_record(store, pack_id, key, ("hr",))
        if not config.llm_configured():
            raise HTTPException(status_code=503, detail="LLM gateway is not configured on the server.")
        level = ((record["pack"].get("ownership") or {}).get("replacement") or {}).get("level", "low")
        rule = analysis.retention_call(body.current, body.offer, body.band_max, level)
        usage = Usage()
        try:
            async with asyncio.timeout(config.LLM_TIMEOUT_S + 10):
                result = await counter_offer(record, rule, usage)
        except (LLMError, TimeoutError) as e:
            raise HTTPException(status_code=502, detail=str(e) or "The Counter-offer Analyst timed out.")
        record["pack"]["counter"] = {**result, "rule": rule, "at": datetime.now(timezone.utc).isoformat(), "usage": {"prompt": usage.prompt, "completion": usage.completion, "calls": usage.calls}}
        record["version"] += 1
        await store.set(f"pack:{pack_id}", record)
        return record["pack"]["counter"]
    finally:
        await store.close()


@app.post("/api/run")
async def run(body: RunRequest, request: Request):
    return StreamingResponse(
        run_stream(body),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
    )


app.mount("/static", StaticFiles(directory=ROOT / "static"), name="static")
