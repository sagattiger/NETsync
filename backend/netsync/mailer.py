"""Sending email with the SMTP server in .env (NETSYNC_SMTP_*): reports and maintenance notices."""

from __future__ import annotations

from email.message import EmailMessage

import aiosmtplib

from netsync.config import get_settings


class MailNotConfigured(RuntimeError):
    pass


def configured() -> bool:
    return bool(get_settings().smtp_host)


async def send(to: list[str], subject: str, text: str, html: str | None = None) -> None:
    """One message to all of ``to`` (each recipient sees only their own address: Bcc)."""
    s = get_settings()
    if not s.smtp_host:
        raise MailNotConfigured("Email isn't set up: fill in NETSYNC_SMTP_HOST and the other NETSYNC_SMTP_* values in .env")
    if not to:
        return
    msg = EmailMessage()
    msg["From"] = s.smtp_from
    msg["To"] = s.smtp_from if len(to) > 1 else to[0]
    if len(to) > 1:
        msg["Bcc"] = ", ".join(to)
    msg["Subject"] = subject
    msg.set_content(text)
    if html:
        msg.add_alternative(html, subtype="html")
    await aiosmtplib.send(msg, hostname=s.smtp_host, port=s.smtp_port, username=s.smtp_user or None,
                          password=s.smtp_password or None, start_tls=s.smtp_port == 587, use_tls=s.smtp_port == 465)
