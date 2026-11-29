"""Pack storage on Upstash Redis over REST. Optional: without the two env vars nothing is stored and the app runs as before.

One pack is one key (pack:<id>) holding the public pack, a slim copy of what the verifier needs, three role keys,
and whatever the leaver and the newcomer send back. Entries expire after 60 days.
"""
import json
import secrets

import httpx

from . import config


class Store:
    def __init__(self) -> None:
        self.enabled = bool(config.UPSTASH_URL and config.UPSTASH_TOKEN)
        self.http = (
            httpx.AsyncClient(base_url=config.UPSTASH_URL, headers={"Authorization": f"Bearer {config.UPSTASH_TOKEN}"}, timeout=10)
            if self.enabled
            else None
        )

    async def post(self, path: str, body):
        """One request with one retry on a timeout or a dropped connection: a far-away Redis sometimes stalls once."""
        for attempt in (1, 2):
            try:
                r = await self.http.post(path, json=body)
                r.raise_for_status()
                return r
            except (httpx.TimeoutException, httpx.TransportError):
                if attempt == 2:
                    raise

    async def command(self, *parts: str):
        r = await self.post("/", list(parts))
        data = r.json()
        if "error" in data:
            raise RuntimeError(f"Redis: {data['error']}")
        return data["result"]

    async def pipeline(self, *commands: list[str]) -> list:
        """Several commands in one round trip (Upstash /pipeline). Returns their results in order."""
        r = await self.post("/pipeline", [list(c) for c in commands])
        out = r.json()
        for item in out:
            if "error" in item:
                raise RuntimeError(f"Redis: {item['error']}")
        return [item["result"] for item in out]

    async def get(self, key: str) -> dict | None:
        raw = await self.command("GET", key)
        return json.loads(raw) if raw else None

    async def set(self, key: str, value: dict, ttl_s: int = 60 * 86400) -> None:
        await self.command("SET", key, json.dumps(value, default=str), "EX", str(ttl_s))

    async def close(self) -> None:
        if self.http:
            await self.http.aclose()


def new_id() -> str:
    return secrets.token_urlsafe(6)


def new_key() -> str:
    return secrets.token_urlsafe(30)
