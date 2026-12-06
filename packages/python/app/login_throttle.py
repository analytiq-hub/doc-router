"""Throttle password sign-in attempts (Phase 0 S8, docs/aws_marketplace_ami_plan.md).

Failed attempts are counted per email and per client IP in the ``login_attempts`` collection
(shared by every uvicorn worker and kept across restarts; a TTL index purges old rows). Once a key
has too many failures inside the window, sign-in for it answers 429 with ``Retry-After`` until the
oldest counted failure leaves the window. A successful sign-in clears the email's failures.

The per-IP limit is higher than the per-email one: many people can share one office address.
The client IP is ``X-Real-IP`` as set by our nginx (it overwrites any value a client sends), else
the socket peer.
"""

from __future__ import annotations

import math
import os
from datetime import UTC, datetime, timedelta

from fastapi import HTTPException, Request

COLLECTION = "login_attempts"


def _int_env(name: str, default: int) -> int:
    try:
        return max(int(os.getenv(name, str(default))), 1)
    except ValueError:
        return default


def window() -> timedelta:
    return timedelta(minutes=_int_env("LOGIN_THROTTLE_WINDOW_MINUTES", 15))


def max_failures_per_email() -> int:
    return _int_env("LOGIN_MAX_FAILURES_PER_EMAIL", 5)


def max_failures_per_ip() -> int:
    return _int_env("LOGIN_MAX_FAILURES_PER_IP", 20)


def client_ip(request: Request) -> str:
    real_ip = (request.headers.get("x-real-ip") or "").strip()
    if real_ip:
        return real_ip
    return request.client.host if request.client else "unknown"


def _email_key(email: str) -> str:
    return f"email:{email.strip().lower()}"


def _ip_key(ip: str) -> str:
    return f"ip:{ip}"


def _as_utc(value: datetime) -> datetime:
    return value if value.tzinfo else value.replace(tzinfo=UTC)


async def _retry_after_seconds(db, key: str, limit: int, now: datetime) -> int | None:
    """Seconds until ``key`` may try again, or None when it is under its limit."""
    since = now - window()
    recent = (
        await db[COLLECTION]
        .find({"key": key, "created_at": {"$gte": since}}, projection={"created_at": 1})
        .sort("created_at", -1)
        .limit(limit)
        .to_list(length=limit)
    )
    if len(recent) < limit:
        return None
    oldest_counted = _as_utc(recent[-1]["created_at"])
    return max(math.ceil((oldest_counted + window() - now).total_seconds()), 1)


async def check_allowed(db, email: str, ip: str) -> None:
    """Raise 429 (with ``Retry-After``) when the email or the IP is over its limit."""
    now = datetime.now(UTC)
    waits = [
        await _retry_after_seconds(db, _email_key(email), max_failures_per_email(), now),
        await _retry_after_seconds(db, _ip_key(ip), max_failures_per_ip(), now),
    ]
    wait = max((w for w in waits if w is not None), default=None)
    if wait is not None:
        raise HTTPException(
            status_code=429,
            detail=f"Too many failed sign-in attempts. Try again in {math.ceil(wait / 60)} minute(s).",
            headers={"Retry-After": str(wait)},
        )


async def record_failure(db, email: str, ip: str) -> None:
    now = datetime.now(UTC)
    expires = now + window()
    await db[COLLECTION].insert_many(
        [
            {"key": _email_key(email), "created_at": now, "expires_at": expires},
            {"key": _ip_key(ip), "created_at": now, "expires_at": expires},
        ]
    )


async def clear_email(db, email: str) -> None:
    await db[COLLECTION].delete_many({"key": _email_key(email)})
