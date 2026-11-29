"""One function: a plain-text email through Brevo's transactional API. Optional: without BREVO_API_KEY nothing is sent.

Gmail SMTP was the first sender; it drops the password step from Vercel's network, so the HTTP API replaced it on 2026-11-30.
Who gets mail is decided per pack in the Share popup, never here. A failed email never fails a request; it returns False.
"""
import traceback
from email.utils import parseaddr

import httpx

from . import config

BREVO_SEND = "https://api.brevo.com/v3/smtp/email"


async def send(to: str, subject: str, text: str) -> bool:
    if not (config.mail_configured() and to):
        return False
    name, address = parseaddr(config.MAIL_FROM)
    body = {"sender": {"name": name or "Handover Pack", "email": address}, "to": [{"email": to}], "subject": subject, "textContent": text}
    try:
        async with httpx.AsyncClient(timeout=20) as http:
            r = await http.post(BREVO_SEND, headers={"api-key": config.BREVO_API_KEY, "accept": "application/json"}, json=body)
        if r.status_code >= 300:
            print(f"mail: Brevo answered {r.status_code}: {r.text[:200]}")  # the key, the sender or the address; never the body
            return False
        return True
    except Exception:
        traceback.print_exc()
        return False
