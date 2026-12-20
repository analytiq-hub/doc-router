"""Browser login and OAuth (Google/GitHub) — replaces NextAuth credential/OAuth providers."""

from __future__ import annotations

import logging
import os
import re
import secrets
from datetime import UTC, datetime, timedelta
from urllib.parse import urlencode, urlparse

import bcrypt
import httpx
import jwt
from bcrypt import gensalt, hashpw
from bson import ObjectId
from fastapi import APIRouter, Depends, HTTPException, Query, Request, Response
from fastapi.responses import RedirectResponse
from pydantic import BaseModel, Field

import analytiq_data as ad
from app.password_policy import validate_password
from app.deployment import deployment_mode, is_aws_marketplace
from app.account.oauth_provision import provision_oauth_signin
from app.account.oauth_models import OAuthAccountData, OAuthSignInRequest
from app import email_transport, email_utils, login_throttle
from app.auth import get_current_user, get_session_user
from app.routes.users import verify_current_password
from app.models import User as CurrentUser
from app.routes.emails import send_registration_verification_email_for_user
from app.frontend_origins import normalize_app_origin
from app.session_jwt import (
    ALGORITHM,
    clear_session_cookie,
    mint_session_jwt,
    require_app_secret,
    set_session_cookie,
)

logger = logging.getLogger(__name__)

account_auth_router = APIRouter()

SYSTEM_ROLE_SYSADMIN = "sysadmin"
OAUTH_STATE_TTL = timedelta(minutes=10)

def _auth_google_id() -> str:
    return os.getenv("AUTH_GOOGLE_ID", "")


def _auth_google_secret() -> str:
    return os.getenv("AUTH_GOOGLE_SECRET", "")


def _auth_github_id() -> str:
    return os.getenv("AUTH_GITHUB_ID", "")


def _auth_github_secret() -> str:
    return os.getenv("AUTH_GITHUB_SECRET", "")


def _public_url() -> str:
    return ad.common.public_url()


class LoginRequest(BaseModel):
    email: str = Field(..., min_length=3)
    password: str = Field(..., min_length=1)


class SessionUser(BaseModel):
    id: str
    email: str
    name: str | None = None
    is_sysadmin: bool = False
    # The account still has its bootstrap password; the UI asks for a new one (Phase 1b).
    password_change_required: bool = False


class LoginResponse(BaseModel):
    """The session token is only in the httpOnly cookie, never in the body (S3)."""

    user: SessionUser


class AppSessionUser(BaseModel):
    id: str
    email: str
    name: str | None = None
    isSysadmin: bool
    passwordChangeRequired: bool = False


class AppSessionPayload(BaseModel):
    """JSON shape expected by the frontend (`AppSession`). No token: the browser authenticates
    with the httpOnly cookie only, so script (and XSS) never sees a session token."""

    user: AppSessionUser
    expires: str


class AppSessionResponse(BaseModel):
    session: AppSessionPayload | None


class RegisterRequest(BaseModel):
    email: str = Field(..., min_length=3)
    password: str = Field(..., min_length=1)
    name: str = Field(..., min_length=1)


class RegisterResponse(BaseModel):
    success: bool = True
    message: str


def _oauth_api_base_url(app_origin: str | None = None) -> str:
    """Public URL prefix that reaches FastAPI (``/fastapi`` proxy on the SPA origin)."""
    base = (app_origin or _public_url()).rstrip("/")
    return f"{base}/fastapi"


def _safe_return_path(return_to: str | None) -> str:
    if not return_to or not return_to.startswith("/") or return_to.startswith("//"):
        return "/dashboard"
    parsed = urlparse(return_to)
    if parsed.scheme or parsed.netloc:
        return "/dashboard"
    return return_to


def _oauth_state(*, provider: str, return_to: str, app_origin: str | None = None) -> str:
    secret = require_app_secret()
    now = datetime.now(UTC)
    exp = now + OAUTH_STATE_TTL
    payload: dict[str, object] = {
        "provider": provider,
        "return_to": return_to,
        "nonce": secrets.token_urlsafe(16),
        "exp": int(exp.timestamp()),
        "iat": int(now.timestamp()),
    }
    if app_origin:
        payload["app_origin"] = app_origin
    return jwt.encode(payload, secret, algorithm=ALGORITHM)


def _decode_oauth_state_payload(state: str, *, provider: str) -> dict[str, str | None]:
    secret = require_app_secret()
    try:
        payload = jwt.decode(state, secret, algorithms=[ALGORITHM])
    except jwt.PyJWTError:
        raise HTTPException(status_code=400, detail="Invalid OAuth state")
    if payload.get("provider") != provider:
        raise HTTPException(status_code=400, detail="OAuth state provider mismatch")
    raw_origin = payload.get("app_origin")
    app_origin = normalize_app_origin(raw_origin if isinstance(raw_origin, str) else None)
    return {
        "return_to": _safe_return_path(payload.get("return_to")),
        "app_origin": app_origin,
    }


def _decode_oauth_state(state: str, *, provider: str) -> str:
    return _decode_oauth_state_payload(state, provider=provider)["return_to"] or "/dashboard"


async def _session_user_for_id(user_id: str) -> SessionUser:
    db = ad.common.get_async_db()
    user = await db.users.find_one({"_id": ObjectId(user_id)})
    if not user:
        raise HTTPException(status_code=401, detail="User not found")
    return SessionUser(
        id=user_id,
        email=user["email"],
        name=user.get("name"),
        is_sysadmin=user.get("system_role") == SYSTEM_ROLE_SYSADMIN,
        password_change_required=bool(user.get("password_change_required")),
    )


def _complete_redirect(
    request: Request,
    token: str,
    return_to: str,
    app_origin: str | None = None,
) -> RedirectResponse:
    """OAuth success: set httpOnly session cookie and send the browser to the app."""
    target = return_to if return_to.startswith("/") else "/dashboard"
    base = (app_origin or _public_url()).rstrip("/")
    url = f"{base}{target}"
    response = RedirectResponse(url=url, status_code=302)
    set_session_cookie(response, request, token)
    return response


async def _app_session_payload_for_user_async(user_id: str) -> AppSessionPayload:
    su = await _session_user_for_id(user_id)
    expires = datetime.now(UTC).replace(microsecond=0).isoformat() + "Z"
    return AppSessionPayload(
        user=AppSessionUser(
            id=su.id,
            email=su.email,
            name=su.name,
            isSysadmin=su.is_sysadmin,
            passwordChangeRequired=su.password_change_required,
        ),
        expires=expires,
    )


@account_auth_router.get(
    "/v0/account/auth/session",
    response_model=AppSessionResponse,
    tags=["account/auth"],
)
async def get_browser_session(user: CurrentUser = Depends(get_session_user)):
    payload = await _app_session_payload_for_user_async(user.user_id)
    return AppSessionResponse(session=payload)


@account_auth_router.delete("/v0/account/auth/session", tags=["account/auth"])
async def delete_browser_session(request: Request, response: Response):
    clear_session_cookie(response, request)
    return {"ok": True}


_REGISTER_SUCCESS_MESSAGE = (
    "Registration successful. Please check your email to verify your account."
)


class AuthCapabilities(BaseModel):
    """What the sign-in page offers (public): email-based flows and OAuth providers."""

    email_enabled: bool
    registration_enabled: bool
    google: bool
    github: bool
    #: DEPLOYMENT_MODE: "default" or "aws-marketplace" (enterprise-only teams, no credits or plans).
    deployment_mode: str = "default"
    #: AWS Marketplace only: the bootstrap admin still has its initial password (the EC2 instance
    #: ID), so the sign-in page explains how to sign in the first time.
    initial_admin_sign_in: bool = False


async def _initial_admin_sign_in_pending() -> bool:
    """The AMI's bootstrap admin exists and has not changed its initial password yet."""
    if not is_aws_marketplace():
        return False
    admin_email = os.getenv("ADMIN_EMAIL") or "admin"
    try:
        admin = await ad.common.get_async_db().users.find_one(
            {"email": admin_email}, {"password_change_required": 1}
        )
    except Exception as e:
        logger.warning(f"Could not check the bootstrap admin for the sign-in hint: {e}")
        return False
    return bool(admin and admin.get("password_change_required"))


@account_auth_router.get("/v0/account/auth/capabilities", response_model=AuthCapabilities, tags=["account/auth"])
async def get_auth_capabilities():
    """Public: lets the sign-in page hide Register (no email) and unconfigured OAuth buttons."""
    email_on = await email_transport.email_enabled(ad.common.get_analytiq_client())
    return AuthCapabilities(
        email_enabled=email_on,
        registration_enabled=email_on,  # registration needs the verification email
        google=bool(_auth_google_id() and _auth_google_secret()),
        github=bool(_auth_github_id() and _auth_github_secret()),
        deployment_mode=deployment_mode(),
        initial_admin_sign_in=await _initial_admin_sign_in_pending(),
    )


# --- Change your own email address ---------------------------------------------------------------

EMAIL_CHANGE_TTL = timedelta(hours=24)
_EMAIL_SHAPE = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")


class EmailChangeRequest(BaseModel):
    new_email: str = Field(..., min_length=3)
    # Required when the account has a password (an OAuth-only account has none).
    current_password: str | None = None


class EmailChangeResponse(BaseModel):
    status: str  # "changed" (no email configured: done now) | "pending" (confirmation link sent)
    email: str  # the account's email after this call (unchanged while pending)
    pending_email: str | None = None


class EmailChangeConfirm(BaseModel):
    token: str


@account_auth_router.post("/v0/account/auth/email-change", response_model=EmailChangeResponse, tags=["account/auth"])
async def request_email_change(body: EmailChangeRequest, current_user: CurrentUser = Depends(get_current_user)):
    """Change your own email address (e.g. the AMI's bootstrap ``admin`` adding a real one).

    Requires the current password (when the account has one) and an address no other account uses.
    With email configured, a confirmation link goes to the new address and the account keeps its
    current address until the link is used (so a typo cannot lock anyone out). Without email, the
    change applies at once.
    """
    analytiq_client = ad.common.get_analytiq_client()
    db = ad.common.get_async_db(analytiq_client)
    new_email = body.new_email.strip()
    if not _EMAIL_SHAPE.match(new_email):
        raise HTTPException(status_code=400, detail="Enter a valid email address")
    user = await db.users.find_one({"_id": ObjectId(current_user.user_id)})
    if not user:
        raise HTTPException(status_code=404, detail="User not found")
    if new_email == user["email"]:
        raise HTTPException(status_code=400, detail="That is already your email address")
    await verify_current_password(db, current_user.user_id, body.current_password)
    if await db.users.find_one({"email": new_email}, projection={"_id": 1}):
        raise HTTPException(status_code=400, detail="Another account already uses that email address")

    if not await email_transport.email_enabled(analytiq_client):
        await db.users.update_one({"_id": user["_id"]}, {"$set": {"email": new_email, "email_verified": True}})
        await db.email_changes.delete_many({"user_id": current_user.user_id})
        logger.info(f"User {current_user.user_id} changed email (no email transport: applied at once)")
        return EmailChangeResponse(status="changed", email=new_email)

    token = f"emc_{secrets.token_urlsafe(32)}"
    expires = datetime.now(UTC) + EMAIL_CHANGE_TTL
    await db.email_changes.update_one(
        {"user_id": current_user.user_id},
        {"$set": {"user_id": current_user.user_id, "new_email": new_email, "token": token,
                  "created_at": datetime.now(UTC), "expires_at": expires}},
        upsert=True,
    )
    confirm_url = f"{_public_url()}/auth/confirm-email-change?token={token}"
    try:
        await email_utils.send_email(
            analytiq_client,
            to_email=new_email,
            subject=email_utils.get_email_subject("email_change"),
            content=email_utils.get_email_change_content(confirm_url, new_email),
        )
    except Exception as e:
        await db.email_changes.delete_one({"user_id": current_user.user_id})
        logger.error(f"Email change confirmation for user {current_user.user_id} not sent: {e}")
        raise HTTPException(status_code=500, detail=f"Sending the confirmation email failed: {e}") from None
    return EmailChangeResponse(status="pending", email=user["email"], pending_email=new_email)


@account_auth_router.post("/v0/account/auth/email-change/confirm", response_model=EmailChangeResponse, tags=["account/auth"])
async def confirm_email_change(body: EmailChangeConfirm):
    """Apply a pending email change. Public: the token from the confirmation email is the proof."""
    db = ad.common.get_async_db()
    pending = await db.email_changes.find_one({"token": body.token})
    if not pending:
        raise HTTPException(status_code=400, detail="This confirmation link is invalid or was already used")
    expires = pending["expires_at"]
    if (expires if expires.tzinfo else expires.replace(tzinfo=UTC)) < datetime.now(UTC):
        await db.email_changes.delete_one({"_id": pending["_id"]})
        raise HTTPException(status_code=400, detail="This confirmation link has expired; request the change again")
    new_email = pending["new_email"]
    if await db.users.find_one({"email": new_email}, projection={"_id": 1}):
        await db.email_changes.delete_one({"_id": pending["_id"]})
        raise HTTPException(status_code=400, detail="Another account already uses that email address")
    result = await db.users.update_one(
        {"_id": ObjectId(pending["user_id"])}, {"$set": {"email": new_email, "email_verified": True}}
    )
    await db.email_changes.delete_one({"_id": pending["_id"]})
    if not result.matched_count:
        raise HTTPException(status_code=400, detail="The account no longer exists")
    logger.info(f"User {pending['user_id']} confirmed an email change")
    return EmailChangeResponse(status="changed", email=new_email)


@account_auth_router.post("/v0/account/auth/register", response_model=RegisterResponse, tags=["account/auth"])
async def register_with_password(body: RegisterRequest):
    if not await email_transport.email_enabled(ad.common.get_analytiq_client()):
        # Accounts must verify their email; without email, an admin creates or invites users.
        raise HTTPException(
            status_code=403,
            detail="Self-registration is disabled because email is not configured. Ask an administrator for an account or an invitation.",
        )
    db = ad.common.get_async_db()
    validate_password(body.password)
    hashed_password = hashpw(body.password.encode("utf-8"), gensalt(12)).decode("utf-8")

    existing_user = await db.users.find_one({"email": body.email})
    if existing_user:
        if existing_user.get("email_verified"):
            raise HTTPException(status_code=400, detail="User already exists")
        user_id = str(existing_user["_id"])
        await db.users.update_one(
            {"_id": existing_user["_id"]},
            {"$set": {"name": body.name, "password": hashed_password}},
        )
    else:
        result = await db.users.insert_one({
            "email": body.email,
            "password": hashed_password,
            "name": body.name,
            "email_verified": False,
            "created_at": datetime.now(UTC),
        })
        user_id = str(result.inserted_id)

    try:
        await send_registration_verification_email_for_user(user_id)
    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"register_with_password(): failed to send verification email for {user_id}: {e}")
        raise HTTPException(status_code=500, detail="Registration failed")

    return RegisterResponse(message=_REGISTER_SUCCESS_MESSAGE)


_DUMMY_HASH: bytes | None = None


def _dummy_password_hash() -> bytes:
    global _DUMMY_HASH
    if _DUMMY_HASH is None:
        _DUMMY_HASH = bcrypt.hashpw(secrets.token_hex(16).encode(), bcrypt.gensalt(12))
    return _DUMMY_HASH


@account_auth_router.post("/v0/account/auth/login", response_model=LoginResponse, tags=["account/auth"])
async def login_with_password(request: Request, response: Response, body: LoginRequest):
    """Password sign-in. Failures are throttled per email and per IP (``app/login_throttle.py``)
    and answer the same message whether the email is unknown or the password wrong, so the
    endpoint does not reveal which accounts exist."""
    db = ad.common.get_async_db()
    ip = login_throttle.client_ip(request)
    await login_throttle.check_allowed(db, body.email, ip)

    user = await db.users.find_one({"email": body.email})
    stored = (user or {}).get("password")
    if isinstance(stored, str):
        stored = stored.encode("utf-8")
    if not stored:
        # Same bcrypt cost as a real check, so response time does not reveal unknown emails.
        bcrypt.checkpw(body.password.encode("utf-8"), _dummy_password_hash())
    if not stored or not bcrypt.checkpw(body.password.encode("utf-8"), stored):
        await login_throttle.record_failure(db, body.email, ip)
        raise HTTPException(status_code=401, detail="Invalid email or password")

    # Only after the password matched, so it does not reveal unverified accounts.
    if not user.get("email_verified"):
        raise HTTPException(status_code=401, detail="Please verify your email before logging in")

    await login_throttle.clear_email(db, body.email)
    user_id = str(user["_id"])
    session_user = await _session_user_for_id(user_id)
    token = mint_session_jwt(
        user_id=user_id,
        user_name=session_user.name,
        email=session_user.email,
    )
    set_session_cookie(response, request, token)
    return LoginResponse(user=session_user)


@account_auth_router.get("/v0/account/auth/google/start", tags=["account/auth"])
async def google_oauth_start(
    return_to: str | None = Query(None),
    app_origin: str | None = Query(None),
):
    if not _auth_google_id() or not _auth_google_secret():
        raise HTTPException(status_code=503, detail="Google sign-in is not configured")
    return_to = _safe_return_path(return_to)
    origin = normalize_app_origin(app_origin)
    state = _oauth_state(provider="google", return_to=return_to, app_origin=origin)
    redirect_uri = f"{_oauth_api_base_url(origin)}/v0/account/auth/google/callback"
    params = urlencode({
        "client_id": _auth_google_id(),
        "redirect_uri": redirect_uri,
        "response_type": "code",
        "scope": "openid email profile",
        "state": state,
        "prompt": "consent",
        "access_type": "offline",
    })
    return RedirectResponse(f"https://accounts.google.com/o/oauth2/v2/auth?{params}", status_code=302)


@account_auth_router.get("/v0/account/auth/google/callback", tags=["account/auth"])
async def google_oauth_callback(
    request: Request,
    code: str | None = Query(None),
    state: str | None = Query(None),
    error: str | None = Query(None),
):
    if error:
        raise HTTPException(status_code=400, detail=f"Google OAuth error: {error}")
    if not code or not state:
        raise HTTPException(status_code=400, detail="Missing OAuth code or state")
    oauth_ctx = _decode_oauth_state_payload(state, provider="google")
    return_to = oauth_ctx["return_to"] or "/dashboard"
    app_origin = oauth_ctx.get("app_origin")
    redirect_uri = f"{_oauth_api_base_url(app_origin)}/v0/account/auth/google/callback"

    async with httpx.AsyncClient(timeout=30.0) as client:
        token_resp = await client.post(
            "https://oauth2.googleapis.com/token",
            data={
                "code": code,
                "client_id": _auth_google_id(),
                "client_secret": _auth_google_secret(),
                "redirect_uri": redirect_uri,
                "grant_type": "authorization_code",
            },
        )
        if token_resp.status_code >= 400:
            logger.warning(f"Google token exchange failed: {token_resp.text}")
            raise HTTPException(status_code=400, detail="Failed to exchange Google OAuth code")
        token_data = token_resp.json()

        user_resp = await client.get(
            "https://www.googleapis.com/oauth2/v3/userinfo",
            headers={"Authorization": f"Bearer {token_data['access_token']}"},
        )
        if user_resp.status_code >= 400:
            raise HTTPException(status_code=400, detail="Failed to load Google profile")
        profile = user_resp.json()

    email = profile.get("email")
    if not email:
        raise HTTPException(status_code=400, detail="Google account has no email")

    oauth_request = OAuthSignInRequest(
        email=email,
        name=profile.get("name"),
        email_verified=bool(profile.get("email_verified")),
        provider="google",
        provider_account_id=str(profile.get("sub")),
        account=OAuthAccountData(
            access_token=token_data.get("access_token"),
            expires_at=int(datetime.now(UTC).timestamp()) + int(token_data.get("expires_in", 3600))
            if token_data.get("expires_in")
            else None,
            token_type=token_data.get("token_type"),
            scope=token_data.get("scope"),
            id_token=token_data.get("id_token"),
            refresh_token=token_data.get("refresh_token"),
        ),
    )
    user_id, _ = await provision_oauth_signin(oauth_request)
    session_user = await _session_user_for_id(user_id)
    token = mint_session_jwt(user_id=user_id, user_name=session_user.name, email=session_user.email)
    return _complete_redirect(request, token, return_to, app_origin)


@account_auth_router.get("/v0/account/auth/github/start", tags=["account/auth"])
async def github_oauth_start(
    return_to: str | None = Query(None),
    app_origin: str | None = Query(None),
):
    if not _auth_github_id() or not _auth_github_secret():
        raise HTTPException(status_code=503, detail="GitHub sign-in is not configured")
    return_to = _safe_return_path(return_to)
    origin = normalize_app_origin(app_origin)
    state = _oauth_state(provider="github", return_to=return_to, app_origin=origin)
    redirect_uri = f"{_oauth_api_base_url(origin)}/v0/account/auth/github/callback"
    params = urlencode({
        "client_id": _auth_github_id(),
        "redirect_uri": redirect_uri,
        "scope": "read:user user:email",
        "state": state,
    })
    return RedirectResponse(f"https://github.com/login/oauth/authorize?{params}", status_code=302)


async def _github_primary_email(client: httpx.AsyncClient, access_token: str) -> tuple[str, bool]:
    emails_resp = await client.get(
        "https://api.github.com/user/emails",
        headers={
            "Authorization": f"Bearer {access_token}",
            "Accept": "application/vnd.github+json",
        },
    )
    if emails_resp.status_code >= 400:
        raise HTTPException(status_code=400, detail="Failed to load GitHub emails")
    emails = emails_resp.json()
    primary = next((e for e in emails if e.get("primary")), None)
    if not primary:
        primary = emails[0] if emails else None
    if not primary or not primary.get("email"):
        raise HTTPException(status_code=400, detail="GitHub account has no email")
    return primary["email"], bool(primary.get("verified"))


@account_auth_router.get("/v0/account/auth/github/callback", tags=["account/auth"])
async def github_oauth_callback(
    request: Request,
    code: str | None = Query(None),
    state: str | None = Query(None),
    error: str | None = Query(None),
    error_description: str | None = Query(None),
):
    if error:
        detail = error_description or error
        raise HTTPException(status_code=400, detail=f"GitHub OAuth error: {detail}")
    if not code or not state:
        raise HTTPException(status_code=400, detail="Missing OAuth code or state")
    oauth_ctx = _decode_oauth_state_payload(state, provider="github")
    return_to = oauth_ctx["return_to"] or "/dashboard"
    app_origin = oauth_ctx.get("app_origin")
    redirect_uri = f"{_oauth_api_base_url(app_origin)}/v0/account/auth/github/callback"

    async with httpx.AsyncClient(timeout=30.0) as client:
        token_resp = await client.post(
            "https://github.com/login/oauth/access_token",
            headers={"Accept": "application/json"},
            data={
                "client_id": _auth_github_id(),
                "client_secret": _auth_github_secret(),
                "code": code,
                "redirect_uri": redirect_uri,
            },
        )
        if token_resp.status_code >= 400:
            logger.warning(f"GitHub token exchange failed: {token_resp.text}")
            raise HTTPException(status_code=400, detail="Failed to exchange GitHub OAuth code")
        token_data = token_resp.json()
        access_token = token_data.get("access_token")
        if not access_token:
            raise HTTPException(status_code=400, detail="GitHub did not return an access token")

        user_resp = await client.get(
            "https://api.github.com/user",
            headers={
                "Authorization": f"Bearer {access_token}",
                "Accept": "application/vnd.github+json",
            },
        )
        if user_resp.status_code >= 400:
            raise HTTPException(status_code=400, detail="Failed to load GitHub profile")
        profile = user_resp.json()

        email = profile.get("email")
        email_verified = False
        if email:
            email_verified = True
        else:
            email, email_verified = await _github_primary_email(client, access_token)

    oauth_request = OAuthSignInRequest(
        email=email,
        name=profile.get("name") or profile.get("login"),
        email_verified=email_verified,
        provider="github",
        provider_account_id=str(profile.get("id")),
        account=OAuthAccountData(
            access_token=access_token,
            token_type=token_data.get("token_type"),
            scope=token_data.get("scope"),
        ),
    )
    user_id, _ = await provision_oauth_signin(oauth_request)
    session_user = await _session_user_for_id(user_id)
    token = mint_session_jwt(user_id=user_id, user_name=session_user.name, email=session_user.email)
    return _complete_redirect(request, token, return_to, app_origin)
