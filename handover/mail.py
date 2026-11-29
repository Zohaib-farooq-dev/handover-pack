"""One function: a plain-text email over SMTP (Gmail with an app password). Optional: without SMTP_USER and SMTP_PASS nothing is sent.

Who gets mail is decided per pack in the Share popup, never here. A failed email never fails a request; it returns False.
"""
import asyncio
import smtplib
import traceback
from email.message import EmailMessage

from . import config


def send_blocking(to: str, subject: str, text: str) -> None:
    msg = EmailMessage()
    msg["From"], msg["To"], msg["Subject"] = config.MAIL_FROM, to, subject
    msg.set_content(text)
    with smtplib.SMTP(config.SMTP_HOST, config.SMTP_PORT, timeout=20) as s:
        s.starttls()
        s.login(config.SMTP_USER, config.SMTP_PASS)
        s.send_message(msg)


async def send(to: str, subject: str, text: str) -> bool:
    if not (config.mail_configured() and to):
        return False
    try:
        await asyncio.to_thread(send_blocking, to, subject, text)
        return True
    except Exception:
        traceback.print_exc()
        return False
