# Standard library imports
import os
import logging
from datetime import UTC, datetime, timedelta
from typing import Optional, Tuple
from contextlib import asynccontextmanager
from bson import ObjectId

# Third-party imports
from fastapi import (
    Cookie,
    FastAPI, HTTPException, Depends, Security, Request, Header
)
from fastapi.security import HTTPBearer, HTTPAuthorizationCredentials
import jwt
from jwt.exceptions import PyJWTError
from dotenv import load_dotenv

# Local imports
import analytiq_data as ad

from app.frontend_origins import frontend_origins
from app.models import User
from app.session_jwt import (
    SESSION_COOKIE_NAME,
    decode_session_jwt,
    is_legacy_session_payload,
    legacy_sessions_cutoff,
    mint_session_jwt,
)

# Set up the environment variables. This reads the .env file.
ad.common.setup()

# Environment variables
ENV = os.getenv("ENV", "dev")
NEXTAUTH_URL = os.getenv("NEXTAUTH_URL")
FASTAPI_ROOT_PATH = os.getenv("FASTAPI_ROOT_PATH", "/")
MONGODB_URI = os.getenv("MONGODB_URI")

logger = logging.getLogger(__name__)

# JWT settings
ALGORITHM = "HS256"

# Security scheme for JWT authentication (auto_error=False so X-Api-Key can be used instead)
security = HTTPBearer(auto_error=False)

def get_api_context(path: str) -> tuple[str, Optional[str]]:
    """
    Parse the API path to determine context (account vs org) and org_id if present.
    Returns (context_type, organization_id)
    """
    parts = path.split('/')
    if len(parts) > 2 and parts[2] == "account":
        return "account", None
    elif len(parts) > 2 and parts[2] == "orgs":
        return "organization", parts[3]
    return "unknown", None

def is_access_token_expired(stored_token: dict) -> bool:
    """Return True when ``lifetime`` (days) has elapsed since ``created_at``. 0 = no expiry."""
    lifetime = stored_token.get("lifetime") or 0
    try:
        lifetime_days = int(lifetime)
    except (TypeError, ValueError):
        lifetime_days = 0
    if lifetime_days <= 0:
        return False

    created_at = stored_token.get("created_at")
    if not isinstance(created_at, datetime):
        return False
    if created_at.tzinfo is None:
        created_at = created_at.replace(tzinfo=UTC)

    expires_at = created_at + timedelta(days=lifetime_days)
    return datetime.now(UTC) >= expires_at


def extract_org_id_from_path(path: str) -> Optional[str]:
    """
    Extract organization ID from the path.
    """
    parts = path.split('/')
    if len(parts) > 2 and parts[2] == "orgs":
        return parts[3]
    return None

CSRF_SAFE_METHODS = frozenset({"GET", "HEAD", "OPTIONS"})


def check_csrf(request: Optional[Request]) -> None:
    """Cookie-authenticated state changes need a same-origin request with a custom header.

    Applies only when the session cookie authenticates the request; ``Authorization: Bearer`` and
    ``X-Api-Key`` requests are not subject to it (a browser never adds those cross-site).
    """
    if request is None or request.method.upper() in CSRF_SAFE_METHODS:
        return
    origin = (request.headers.get("origin") or "").rstrip("/")
    if origin and origin not in frontend_origins():
        allowed = (os.getenv("NEXTAUTH_URL") or "").rstrip("/")
        logger.warning(f"Cross-origin request rejected: Origin {origin}, site URL {allowed}")
        raise HTTPException(
            status_code=403,
            detail=(
                f"Cross-origin request rejected: this page is at {origin}, but the server accepts "
                f"changes only from {allowed or 'the configured site URL'} (NEXTAUTH_URL)."
            ),
        )
    if (request.headers.get("x-requested-with") or "").lower() != "xmlhttprequest":
        raise HTTPException(status_code=403, detail="Missing X-Requested-With header (CSRF protection)")


def _as_utc(value: datetime) -> datetime:
    return value if value.tzinfo else value.replace(tzinfo=UTC)


async def user_from_session_jwt(
    token: str,
    *,
    request: Optional[Request] = None,
    from_cookie: bool = False,
) -> User:
    """Resolve User from a session JWT (Bearer or httpOnly cookie).

    - The token must carry ``exp`` and not be expired. Exception: a legacy token (issued before
      sessions expired, so no ``exp``) is accepted **from the cookie only** until the
      ``legacy_sessions_until`` cutoff; it is then replaced by a fresh cookie (see
      ``refresh_session_cookie_middleware`` in ``app/main.py``).
    - A token issued before the user's last password change is refused (``password_changed_at``),
      so changing a password ends every other session, a stolen one included.
    """
    db = ad.common.get_async_db()
    try:
        payload = decode_session_jwt(token, allow_legacy=from_cookie)
    except PyJWTError:
        raise HTTPException(
            status_code=401,
            detail="Invalid or expired session token: sign in again.",
        ) from None

    legacy = is_legacy_session_payload(payload)
    if legacy:
        cutoff = await legacy_sessions_cutoff(db)
        if cutoff is None or datetime.now(UTC) >= cutoff:
            raise HTTPException(status_code=401, detail="Session expired: sign in again.")

    user_id = payload.get("userId")
    user_name = payload.get("userName")
    if user_name is None:
        raise HTTPException(status_code=401, detail="Invalid authentication credentials: missing userName")
    if not isinstance(user_id, str) or not ObjectId.is_valid(user_id):
        raise HTTPException(status_code=401, detail="Invalid authentication credentials: bad userId")

    user = await db.users.find_one({"_id": ObjectId(user_id)})
    if not user:
        raise HTTPException(status_code=401, detail=f"User id '{user_id}' not found in database")

    changed = user.get("password_changed_at")
    if isinstance(changed, datetime):
        issued_at = int(payload.get("iat") or 0)
        if issued_at < int(_as_utc(changed).timestamp()):
            raise HTTPException(status_code=401, detail="The password was changed: sign in again.")

    if legacy and request is not None:
        # Swap the never-expiring cookie for one with iat/exp on this response.
        request.state.refreshed_session_token = mint_session_jwt(
            user_id=user_id, user_name=user_name, email=user.get("email") or payload.get("email") or "",
        )

    return User(
        user_id=user_id,
        user_name=user_name,
        token_type="jwt",
    )


async def get_session_user(
    request: Request,
    credentials: Optional[HTTPAuthorizationCredentials] = Security(security),
    session_cookie: Optional[str] = Cookie(None, alias=SESSION_COOKIE_NAME),
):
    """
    Get the current user from JWT session token only (no API tokens allowed).
    Used for endpoints that should only be accessible via browser sessions.
    Accepts Authorization: Bearer or the dr.api-token httpOnly cookie.
    """
    if credentials is not None:
        return await user_from_session_jwt(credentials.credentials, request=request)
    if session_cookie:
        check_csrf(request)
        return await user_from_session_jwt(session_cookie, request=request, from_cookie=True)
    raise HTTPException(status_code=401, detail="No authentication credentials provided")


# Modify get_current_user to validate based on context
async def get_current_user(
    request: Request,
    credentials: Optional[HTTPAuthorizationCredentials] = Security(security),
    x_api_key: Optional[str] = Header(None, alias="X-Api-Key"),
    session_cookie: Optional[str] = Cookie(None, alias=SESSION_COOKIE_NAME),
):
    """
    Validate user based on JWT or API token, considering the API context.
    Account APIs only accept account-level tokens.
    Organization APIs only accept org-specific tokens for that organization.
    Accepts the API token via Authorization: Bearer or X-Api-Key header.
    Browser clients may send the session JWT in the httpOnly cookie (no Bearer).
    """
    db = ad.common.get_async_db()

    # Resolve the raw token: Bearer, X-Api-Key, or session cookie (browser)
    if credentials is not None:
        token = credentials.credentials
    elif x_api_key is not None:
        token = x_api_key
    elif session_cookie is not None:
        check_csrf(request)
        return await user_from_session_jwt(session_cookie, request=request, from_cookie=True)
    else:
        raise HTTPException(status_code=401, detail="No authentication credentials provided")

    # Get API context
    context_type, org_id = get_api_context(request.url.path)

    try:
        # Try JWT first — only possible when Bearer credentials are present
        if credentials is not None:
            return await user_from_session_jwt(token, request=request)
    except HTTPException:
        pass

    # JWT failed or absent — treat token as an API token.
    # Look up by HMAC fingerprint so the stored ciphertext can use a random IV
    # (see ``docs/docrouter_credentials.md`` §4).
    token_query = {"fingerprint": ad.crypto.fingerprint_secret(token)}

    if context_type == "account":
        # For account APIs, only accept account-level tokens
        token_query["organization_id"] = None
    elif context_type == "organization" and org_id:
        # For org APIs, only accept tokens for that specific org
        token_query["organization_id"] = org_id
    else:
        raise HTTPException(status_code=401, detail=f"Invalid API context: '{context_type}'")

    stored_token = await db.access_tokens.find_one(token_query)

    if stored_token:
        if is_access_token_expired(stored_token):
            raise HTTPException(status_code=401, detail="API token expired")

        # Validate that user_id from stored token exists in database
        user = await db.users.find_one({"_id": ObjectId(stored_token["user_id"])})
        if not user:
            raise HTTPException(status_code=401, detail="User not found in database")
        if stored_token.get("organization_id") is None and not user_document_is_sysadmin(user):
            # Account-level tokens are for sysadmins only (also covers a sysadmin demoted later).
            raise HTTPException(status_code=401, detail="Account-level API tokens are for sysadmins only")

        # Extract organization from URL path
        path = request.url.path if request else ""
        org_id = extract_org_id_from_path(path)

        # Check if token's organization matches URL organization
        if org_id and stored_token.get("organization_id") != org_id:
            raise HTTPException(
                status_code=403,
                detail="Token is not valid for this organization"
            )

        return User(
            user_id=stored_token["user_id"],
            user_name=stored_token["name"],
            token_type="api"
        )

    raise HTTPException(status_code=401, detail="Invalid authentication credentials: invalid token")


# Add this helper function to check admin status
async def get_admin_user(
    request: Request,
    credentials: Optional[HTTPAuthorizationCredentials] = Security(security),
    x_api_key: Optional[str] = Header(None, alias="X-Api-Key"),
    session_cookie: Optional[str] = Cookie(None, alias=SESSION_COOKIE_NAME),
):
    user = await get_current_user(request, credentials, x_api_key, session_cookie)

    if not await is_system_admin(user.user_id):
        raise HTTPException(
            status_code=403,
            detail="Admin access required"
        )

    return user

SYSTEM_ROLE_SYSADMIN = "sysadmin"


def user_document_is_sysadmin(user: Optional[dict]) -> bool:
    return bool(user and user.get("system_role") == SYSTEM_ROLE_SYSADMIN)


async def is_system_admin(user_id: str) -> bool:
    """True when the user has platform sysadmin (not org Admin permission group)."""
    db = ad.common.get_async_db()
    db_user = await db.users.find_one({"_id": ObjectId(user_id)}, projection={"system_role": 1})
    return user_document_is_sysadmin(db_user)

async def is_organization_admin(org_id: str, user_id: str) -> bool:
    from analytiq_data.org_permissions import CAPABILITY_ORG_ADMIN, user_has_org_capability

    db = ad.common.get_async_db()
    if await user_has_org_capability(db, org_id, user_id, CAPABILITY_ORG_ADMIN):
        return True
    logger.info(f"User is not an org admin (or org missing): org_id={org_id} user_id={user_id}")
    return False

async def is_organization_member(org_id: str, user_id: str):
    """
    Check if a user is a member of an organization
    """
    db = ad.common.get_async_db()
    org = await db.organizations.find_one(
        {"_id": ObjectId(org_id), "members.user_id": user_id},
        projection={"_id": 1},
    )
    if not org:
        logger.info(f"User is not an org member (or org missing): org_id={org_id} user_id={user_id}")
        return False

    return True


async def users_share_organization(user_id_a: str, user_id_b: str) -> bool:
    """True when both users belong to at least one organization."""
    if user_id_a == user_id_b:
        return True
    db = ad.common.get_async_db()
    shared = await db.organizations.find_one(
        {"members.user_id": {"$all": [user_id_a, user_id_b]}},
        projection={"_id": 1},
    )
    return shared is not None

async def get_admin_or_org_user(
    organization_id: str,
    current_user: User = Depends(get_current_user)
):
    is_admin = await is_system_admin(current_user.user_id)
    if is_admin:
        return current_user
    is_member = await is_organization_member(organization_id, current_user.user_id)
    if not is_member:
        raise HTTPException(status_code=403, detail="You are not a member of this organization")

    return current_user

async def get_org_id_from_token(token: str) -> Optional[str]:
    """
    Resolve an API token to its organization ID.
    
    Args:
        token: The API token to resolve
        
    Returns:
        The organization ID if the token is valid and org-specific, 
        None if account-level token, or raises HTTPException if invalid
        
    Raises:
        HTTPException: If the token is invalid or not found
    """
    db = ad.common.get_async_db()
    stored_token = await db.access_tokens.find_one(
        {"fingerprint": ad.crypto.fingerprint_secret(token)}
    )
    if not stored_token:
        raise HTTPException(status_code=401, detail="Invalid token")
    if is_access_token_expired(stored_token):
        raise HTTPException(status_code=401, detail="API token expired")
    if stored_token.get("organization_id") is None:
        owner = await db.users.find_one({"_id": ObjectId(stored_token["user_id"])}, projection={"system_role": 1})
        if not user_document_is_sysadmin(owner):
            raise HTTPException(status_code=401, detail="Account-level API tokens are for sysadmins only")

    return stored_token.get("organization_id")


from app.org_auth import (
    get_org_user,
    require_org_admin_capability as get_org_admin_user,
    require_org_billing_read as get_org_billing_read_user,
)