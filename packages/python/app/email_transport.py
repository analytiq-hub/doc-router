"""Outbound email transport: Amazon SES, SMTP, or none (Phase 1a, docs/aws_marketplace_ami_plan.md).

Resolved at send time, so settings saved in the UI apply without a restart:

1. ``EMAIL_TRANSPORT=ses|smtp|none`` — a hard override (ops escape hatch).
2. SMTP settings (``cloud_config`` ``type: "smtp"``; ``SMTP_*`` env vars only seed them).
3. Amazon SES when ``SES_FROM_EMAIL`` is set — the behavior of every install before this change.
4. Otherwise ``none``: no email. Self-registration is off, invitations return a link to share,
   verification emails are not sent. This is the AWS Marketplace AMI's default.
"""

from __future__ import annotations

import asyncio
import logging
import os
import smtplib
import ssl
from email.message import EmailMessage
from typing import Literal

import analytiq_data as ad

logger = logging.getLogger(__name__)

Transport = Literal["ses", "smtp", "none"]
TRANSPORTS: tuple[str, ...] = ("ses", "smtp", "none")
SMTP_TIMEOUT_SECS = 20


class EmailNotConfiguredError(RuntimeError):
    """No email transport is configured (transport ``none``)."""


def forced_transport() -> str | None:
    value = (os.getenv("EMAIL_TRANSPORT") or "").strip().lower()
    return value if value in TRANSPORTS else None


def ses_from_email() -> str:
    return (os.getenv("SES_FROM_EMAIL") or "").strip()


async def get_email_transport(analytiq_client) -> Transport:
    forced = forced_transport()
    if forced:
        return forced  # type: ignore[return-value]
    smtp = await ad.cloud.get_smtp_config(analytiq_client)
    if smtp and smtp["host"]:
        return "smtp"
    if ses_from_email():
        return "ses"
    return "none"


async def email_enabled(analytiq_client) -> bool:
    return await get_email_transport(analytiq_client) != "none"


def _build_message(*, from_email: str, to_email: str, subject: str, html: str) -> EmailMessage:
    msg = EmailMessage()
    msg["From"] = from_email
    msg["To"] = to_email
    msg["Subject"] = subject
    msg.set_content("This message needs an email client that can display HTML.")
    msg.add_alternative(html, subtype="html")
    return msg


def _smtp_send_blocking(cfg: dict, msg: EmailMessage) -> None:
    host, port, security = cfg["host"], int(cfg["port"]), cfg.get("security") or "starttls"
    context = ssl.create_default_context()
    if security == "ssl":
        server: smtplib.SMTP = smtplib.SMTP_SSL(host, port, timeout=SMTP_TIMEOUT_SECS, context=context)
    else:
        server = smtplib.SMTP(host, port, timeout=SMTP_TIMEOUT_SECS)
    with server:
        if security == "starttls":
            server.starttls(context=context)
        if cfg.get("username"):
            server.login(cfg["username"], cfg.get("password") or "")
        server.send_message(msg)


async def send_smtp(cfg: dict, *, to_email: str, subject: str, html: str, from_email: str | None = None) -> None:
    sender = (from_email or cfg.get("from_email") or cfg.get("username") or "").strip()
    if not sender:
        raise RuntimeError("SMTP sender address is not set (SMTP 'from' address)")
    msg = _build_message(from_email=sender, to_email=to_email, subject=subject, html=html)
    await asyncio.to_thread(_smtp_send_blocking, cfg, msg)
    logger.info(f"Email sent via SMTP to {to_email} (host {cfg['host']})")
