"""Background work on Vercel: Upstash QStash calls one of our URLs for us, with retries, so no browser has to stay open.

Nothing persists between requests on Vercel and a function ends with its response, so the HR brief (45 s after the run)
is handed to QStash: "POST this URL later". The URL carries a token derived from the pack id and the Upstash token,
so QStash's logs never hold a role key and the server needs no extra secret. Optional: without QSTASH_TOKEN nothing is queued.
"""
import hashlib
import hmac
import traceback

import httpx

from . import config


def pack_token(pack_id: str) -> str:
    """What our own queued request must carry to be believed. Derived, so there is no new secret to keep."""
    return hmac.new(config.UPSTASH_TOKEN.encode(), f"hr:{pack_id}".encode(), hashlib.sha256).hexdigest()


def token_ok(pack_id: str, token: str) -> bool:
    return bool(config.UPSTASH_TOKEN) and hmac.compare_digest(pack_token(pack_id), token or "")


async def publish(url: str, pack_id: str) -> bool:
    """Ask QStash to POST `url` on our behalf. Returns False when not configured or when QStash refused; never raises."""
    if not config.QSTASH_TOKEN or url.startswith(("http://localhost", "http://127.")):  # QStash cannot reach a laptop; use scratch/hr_trigger.py there
        return False
    try:
        async with httpx.AsyncClient(timeout=15) as http:
            r = await http.post(
                f"{config.QSTASH_URL}/v2/publish/{url}",
                headers={"Authorization": f"Bearer {config.QSTASH_TOKEN}", "Upstash-Method": "POST", "Upstash-Retries": "3",
                         "Upstash-Forward-X-Pack-Token": pack_token(pack_id), "Content-Type": "application/json"},
                content="{}",
            )
            r.raise_for_status()
        return True
    except Exception:
        traceback.print_exc()
        return False
