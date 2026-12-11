"""Browser session JWT (HS256, keyed with APP_SECRET like at-rest encryption)."""

from __future__ import annotations

import os
from datetime import UTC, datetime, timedelta
from typing import Any

import jwt

import analytiq_data as ad
from fastapi import Request, Response

ALGORITHM = "HS256"

# Same name as the Next.js route used (`packages/typescript/frontend/src/constants/sessionCookie.ts`).
SESSION_COOKIE_NAME = "dr.api-token"

# Sessions issued before this release carried no ``exp`` (they never expired). Those "legacy"
# tokens are accepted from the cookie only until ``legacy_sessions_until`` (first start of this
# release + the session TTL) and are replaced by a fresh cookie on use; see ``app/auth.py``.
LEGACY_SESSIONS_DOC_ID = "legacy_sessions"


def session_ttl_hours() -> int:
    """Browser session lifetime in hours (``SESSION_TTL_HOURS``, default 168 = 7 days)."""
    try:
        hours = int(os.getenv("SESSION_TTL_HOURS", "168"))
    except ValueError:
        hours = 168
    return max(hours, 1)


def require_app_secret() -> str:
    secret = os.getenv("APP_SECRET")
    if not secret:
        raise RuntimeError("APP_SECRET is not configured")
    return secret


def _request_is_https(request: Request) -> bool:
    """Whether the session cookie gets ``Secure``.

    Decided by the configured site URL (``PUBLIC_URL``), not by request headers a client could
    set (``X-Forwarded-Proto``). Without a site URL, the request's own scheme is used.
    """
    site_url = (ad.common.configured_public_url() or "").lower()
    if site_url:
        return site_url.startswith("https://")
    return request.url.scheme == "https"


def set_session_cookie(response: Response, request: Request, token: str) -> None:
    """httpOnly session cookie for browser clients (SPA-friendly)."""
    response.set_cookie(
        key=SESSION_COOKIE_NAME,
        value=token,
        max_age=session_ttl_hours() * 3600,
        httponly=True,
        secure=_request_is_https(request),
        samesite="lax",
        path="/",
    )


def clear_session_cookie(response: Response, request: Request) -> None:
    response.delete_cookie(
        key=SESSION_COOKIE_NAME,
        httponly=True,
        secure=_request_is_https(request),
        samesite="lax",
        path="/",
    )


def mint_session_jwt(*, user_id: str, user_name: str | None, email: str) -> str:
    name = user_name or email
    now = datetime.now(UTC)
    return jwt.encode(
        {
            "userId": user_id,
            "userName": name,
            "email": email,
            "iat": int(now.timestamp()),
            "exp": int((now + timedelta(hours=session_ttl_hours())).timestamp()),
        },
        require_app_secret(),
        algorithm=ALGORITHM,
    )


def decode_session_jwt(token: str, *, allow_legacy: bool = False) -> dict[str, Any]:
    """Decode and verify a session JWT. ``exp`` is required unless ``allow_legacy`` is set.

    With ``allow_legacy``, a token without ``exp`` is returned (signature still verified); the
    caller decides whether the legacy window is still open. A token *with* an ``exp`` in the past
    is always rejected.
    """
    options = {} if allow_legacy else {"require": ["exp"]}
    return jwt.decode(token, require_app_secret(), algorithms=[ALGORITHM], options=options)


def is_legacy_session_payload(payload: dict[str, Any]) -> bool:
    return "exp" not in payload


async def ensure_legacy_sessions_cutoff(db) -> datetime:
    """Record (once) until when legacy session tokens are accepted; return that time.

    Called at startup. The first start of this release fixes the cutoff; later starts keep it.
    """
    until = datetime.now(UTC) + timedelta(hours=session_ttl_hours())
    await db.system_settings.update_one(
        {"_id": LEGACY_SESSIONS_DOC_ID},
        {"$setOnInsert": {"until": until}},
        upsert=True,
    )
    doc = await db.system_settings.find_one({"_id": LEGACY_SESSIONS_DOC_ID})
    return _as_utc(doc["until"])


async def legacy_sessions_cutoff(db) -> datetime | None:
    doc = await db.system_settings.find_one({"_id": LEGACY_SESSIONS_DOC_ID})
    if not doc or not isinstance(doc.get("until"), datetime):
        return None
    return _as_utc(doc["until"])


def _as_utc(value: datetime) -> datetime:
    return value if value.tzinfo else value.replace(tzinfo=UTC)
