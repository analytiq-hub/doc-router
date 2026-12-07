"""Phase 0 security fixes: session expiry (S1), revocation on password change (S2), no token in
JavaScript (S3), current-password check (S4), CSRF check (S6), Secure cookie from configuration
(S7). See docs/aws_marketplace_ami_plan.md."""

import os
import time
from datetime import UTC, datetime, timedelta

import bcrypt
import jwt
import pytest
from bson import ObjectId
from fastapi.testclient import TestClient

from app.main import app
from app.session_jwt import (
    ALGORITHM,
    LEGACY_SESSIONS_DOC_ID,
    SESSION_COOKIE_NAME,
    decode_session_jwt,
    ensure_legacy_sessions_cutoff,
    mint_session_jwt,
    require_app_secret,
)

pytestmark = pytest.mark.ci  # make tests-ci: representative fast sample

assert os.environ["ENV"] == "pytest"

SESSION_URL = "/v0/account/auth/session"
PASSWORD = "old-password-123"


def _hash(password: str) -> str:
    return bcrypt.hashpw(password.encode("utf-8"), bcrypt.gensalt(4)).decode("utf-8")


async def _make_user(db, *, email: str, password: str | None = PASSWORD, sysadmin: bool = False, **extra) -> str:
    doc = {
        "email": email,
        "name": email.split("@")[0],
        "email_verified": True,
        "created_at": datetime.now(UTC),
        **extra,
    }
    if password is not None:
        doc["password"] = _hash(password)
    if sysadmin:
        doc["system_role"] = "sysadmin"
    result = await db.users.insert_one(doc)
    return str(result.inserted_id)


def _token(user_id: str, email: str) -> str:
    return mint_session_jwt(user_id=user_id, user_name=email.split("@")[0], email=email)


def _legacy_token(user_id: str, email: str) -> str:
    """A session JWT as minted before this release: no iat, no exp."""
    return jwt.encode(
        {"userId": user_id, "userName": email.split("@")[0], "email": email},
        require_app_secret(),
        algorithm=ALGORITHM,
    )


def _expired_token(user_id: str, email: str) -> str:
    past = datetime.now(UTC) - timedelta(hours=2)
    return jwt.encode(
        {
            "userId": user_id,
            "userName": "x",
            "email": email,
            "iat": int((past - timedelta(hours=1)).timestamp()),
            "exp": int(past.timestamp()),
        },
        require_app_secret(),
        algorithm=ALGORITHM,
    )


CSRF_HEADER = {"X-Requested-With": "XMLHttpRequest"}


def _cookie_client(token: str | None = None, *, csrf_header: bool = True) -> TestClient:
    """A browser-like client: the session cookie, plus the CSRF header the SPA always sends."""
    c = TestClient(app, headers=CSRF_HEADER if csrf_header else None)
    if token:
        c.cookies.set(SESSION_COOKIE_NAME, token)
    return c


def _bearer(token: str) -> dict:
    return {"Authorization": f"Bearer {token}"}


def _cookie_from(response) -> str | None:
    for header in response.headers.get_list("set-cookie"):
        if header.startswith(f"{SESSION_COOKIE_NAME}="):
            return header.split(";", 1)[0].split("=", 1)[1]
    return None


async def _set_legacy_cutoff(db, until: datetime) -> None:
    await db.system_settings.update_one(
        {"_id": LEGACY_SESSIONS_DOC_ID}, {"$set": {"until": until}}, upsert=True
    )


# --- S1: expiring sessions -------------------------------------------------------------------


def test_minted_token_has_iat_and_exp(monkeypatch):
    monkeypatch.setenv("SESSION_TTL_HOURS", "5")
    payload = decode_session_jwt(_token(str(ObjectId()), "a@example.com"))
    assert payload["exp"] - payload["iat"] == 5 * 3600


def test_session_cookie_max_age_matches_ttl(monkeypatch):
    monkeypatch.setenv("SESSION_TTL_HOURS", "3")
    from fastapi import Response
    from starlette.requests import Request

    from app.session_jwt import set_session_cookie

    response = Response()
    request = Request({"type": "http", "scheme": "http", "path": "/", "headers": [], "server": ("t", 80)})
    set_session_cookie(response, request, "tok")
    assert "Max-Age=10800" in response.headers["set-cookie"]


def test_decode_requires_exp_unless_legacy_allowed():
    legacy = _legacy_token(str(ObjectId()), "a@example.com")
    with pytest.raises(jwt.MissingRequiredClaimError):
        decode_session_jwt(legacy)
    assert "exp" not in decode_session_jwt(legacy, allow_legacy=True)


def test_expired_token_never_decodes_even_as_legacy():
    with pytest.raises(jwt.ExpiredSignatureError):
        decode_session_jwt(_expired_token(str(ObjectId()), "a@example.com"), allow_legacy=True)


@pytest.mark.asyncio
async def test_valid_token_accepted_by_cookie_and_bearer(test_db):
    uid = await _make_user(test_db, email="valid@example.com")
    token = _token(uid, "valid@example.com")
    assert _cookie_client(token).get(SESSION_URL).status_code == 200
    assert TestClient(app).get(SESSION_URL, headers=_bearer(token)).status_code == 200


@pytest.mark.asyncio
async def test_expired_token_rejected(test_db):
    uid = await _make_user(test_db, email="expired@example.com")
    token = _expired_token(uid, "expired@example.com")
    assert _cookie_client(token).get(SESSION_URL).status_code == 401
    assert TestClient(app).get(SESSION_URL, headers=_bearer(token)).status_code == 401


@pytest.mark.asyncio
async def test_legacy_cookie_accepted_before_cutoff_and_upgraded(test_db):
    uid = await _make_user(test_db, email="legacy@example.com")
    await _set_legacy_cutoff(test_db, datetime.now(UTC) + timedelta(days=1))

    response = _cookie_client(_legacy_token(uid, "legacy@example.com")).get(SESSION_URL)
    assert response.status_code == 200, response.text

    new_token = _cookie_from(response)
    assert new_token, "legacy cookie should be replaced by a fresh one"
    payload = decode_session_jwt(new_token)
    assert payload["userId"] == uid and "exp" in payload and "iat" in payload
    assert _cookie_client(new_token).get(SESSION_URL).status_code == 200


@pytest.mark.asyncio
async def test_legacy_cookie_upgraded_on_get_current_user_routes(test_db):
    uid = await _make_user(test_db, email="legacy2@example.com")
    await _set_legacy_cutoff(test_db, datetime.now(UTC) + timedelta(days=1))
    response = _cookie_client(_legacy_token(uid, "legacy2@example.com")).get("/v0/account/users")
    assert response.status_code != 401, response.text
    assert _cookie_from(response)


@pytest.mark.asyncio
async def test_legacy_cookie_rejected_after_cutoff(test_db):
    uid = await _make_user(test_db, email="late@example.com")
    await _set_legacy_cutoff(test_db, datetime.now(UTC) - timedelta(seconds=1))
    assert _cookie_client(_legacy_token(uid, "late@example.com")).get(SESSION_URL).status_code == 401


@pytest.mark.asyncio
async def test_legacy_cookie_rejected_without_cutoff(test_db):
    uid = await _make_user(test_db, email="nocutoff@example.com")
    await test_db.system_settings.delete_one({"_id": LEGACY_SESSIONS_DOC_ID})
    assert _cookie_client(_legacy_token(uid, "nocutoff@example.com")).get(SESSION_URL).status_code == 401


@pytest.mark.asyncio
async def test_legacy_token_rejected_as_bearer(test_db):
    uid = await _make_user(test_db, email="legacybearer@example.com")
    await _set_legacy_cutoff(test_db, datetime.now(UTC) + timedelta(days=1))
    token = _legacy_token(uid, "legacybearer@example.com")
    assert TestClient(app).get(SESSION_URL, headers=_bearer(token)).status_code == 401
    assert TestClient(app).get("/v0/account/users", headers=_bearer(token)).status_code == 401


@pytest.mark.asyncio
async def test_ensure_legacy_cutoff_is_fixed_on_first_start(test_db, monkeypatch):
    await test_db.system_settings.delete_one({"_id": LEGACY_SESSIONS_DOC_ID})
    monkeypatch.setenv("SESSION_TTL_HOURS", "10")
    first = await ensure_legacy_sessions_cutoff(test_db)
    assert timedelta(hours=9, minutes=59) < first - datetime.now(UTC) <= timedelta(hours=10)
    monkeypatch.setenv("SESSION_TTL_HOURS", "100")
    second = await ensure_legacy_sessions_cutoff(test_db)
    assert abs((second - first).total_seconds()) < 1  # later starts keep the first value




@pytest.mark.asyncio
async def test_bad_user_id_is_401_not_500(test_db):
    token = mint_session_jwt(user_id="not-an-object-id", user_name="x", email="x@example.com")
    assert _cookie_client(token).get(SESSION_URL).status_code == 401


# --- S2: password change revokes older sessions ---------------------------------------------


@pytest.mark.asyncio
async def test_token_issued_before_password_change_rejected(test_db):
    uid = await _make_user(test_db, email="revoked@example.com")
    token = _token(uid, "revoked@example.com")
    await test_db.users.update_one(
        {"_id": ObjectId(uid)},
        {"$set": {"password_changed_at": datetime.now(UTC) + timedelta(seconds=5)}},
    )
    assert _cookie_client(token).get(SESSION_URL).status_code == 401
    assert TestClient(app).get(SESSION_URL, headers=_bearer(token)).status_code == 401


@pytest.mark.asyncio
async def test_token_issued_after_password_change_accepted(test_db):
    uid = await _make_user(
        test_db, email="fresh@example.com", password_changed_at=datetime.now(UTC) - timedelta(hours=1)
    )
    assert _cookie_client(_token(uid, "fresh@example.com")).get(SESSION_URL).status_code == 200


@pytest.mark.asyncio
async def test_legacy_cookie_rejected_once_password_was_changed(test_db):
    uid = await _make_user(
        test_db, email="legacychanged@example.com", password_changed_at=datetime.now(UTC) - timedelta(days=30)
    )
    await _set_legacy_cutoff(test_db, datetime.now(UTC) + timedelta(days=1))
    token = _legacy_token(uid, "legacychanged@example.com")
    assert _cookie_client(token).get(SESSION_URL).status_code == 401


# --- S4: current password required for your own change --------------------------------------


def _change_password(client: TestClient, uid: str, body: dict, headers: dict | None = None):
    return client.put(f"/v0/account/users/{uid}", json=body, headers=headers or {})


@pytest.mark.asyncio
async def test_own_password_change_requires_current_password(test_db):
    uid = await _make_user(test_db, email="self@example.com")
    client = _cookie_client(_token(uid, "self@example.com"))

    assert _change_password(client, uid, {"password": "new-password-456"}).status_code == 400
    wrong = _change_password(client, uid, {"password": "new-password-456", "current_password": "nope"})
    assert wrong.status_code == 400
    assert "current password" in wrong.json()["detail"].lower()

    stored = (await test_db.users.find_one({"_id": ObjectId(uid)}))["password"]
    assert bcrypt.checkpw(PASSWORD.encode(), stored.encode())  # unchanged


@pytest.mark.asyncio
async def test_own_password_change_revokes_other_sessions_and_keeps_caller(test_db):
    uid = await _make_user(test_db, email="change@example.com")
    other_browser = _token(uid, "change@example.com")
    caller = _cookie_client(_token(uid, "change@example.com"))

    # Tokens carry whole seconds: make sure the change happens strictly after their iat.
    time.sleep(1.1)

    response = _change_password(
        caller, uid, {"password": "new-password-456", "current_password": PASSWORD}
    )
    assert response.status_code == 200, response.text

    user = await test_db.users.find_one({"_id": ObjectId(uid)})
    assert isinstance(user.get("password_changed_at"), datetime)
    assert bcrypt.checkpw(b"new-password-456", user["password"].encode())

    new_cookie = _cookie_from(response)
    assert new_cookie, "the caller should get a fresh session cookie"
    assert _cookie_client(new_cookie).get(SESSION_URL).status_code == 200
    assert _cookie_client(other_browser).get(SESSION_URL).status_code == 401


@pytest.mark.asyncio
async def test_oauth_only_user_sets_first_password_without_current(test_db):
    uid = await _make_user(test_db, email="oauth@example.com", password=None)
    client = _cookie_client(_token(uid, "oauth@example.com"))
    response = _change_password(client, uid, {"password": "first-password-1"})
    assert response.status_code == 200, response.text
    assert (await test_db.users.find_one({"_id": ObjectId(uid)})).get("password")


@pytest.mark.asyncio
async def test_sysadmin_resets_other_user_without_current_and_revokes_their_sessions(test_db):
    admin_id = await _make_user(test_db, email="sysadmin-s4@example.com", sysadmin=True)
    target_id = await _make_user(test_db, email="target@example.com")
    target_token = _token(target_id, "target@example.com")
    time.sleep(1.1)

    admin = _cookie_client(_token(admin_id, "sysadmin-s4@example.com"))
    response = _change_password(admin, target_id, {"password": "reset-password-1"})
    assert response.status_code == 200, response.text
    assert _cookie_from(response) is None  # the admin's own session is not touched
    assert _cookie_client(target_token).get(SESSION_URL).status_code == 401
    assert admin.get(SESSION_URL).status_code == 200


@pytest.mark.asyncio
async def test_sysadmin_changing_own_password_needs_current(test_db):
    admin_id = await _make_user(test_db, email="sysadmin-self@example.com", sysadmin=True)
    admin = _cookie_client(_token(admin_id, "sysadmin-self@example.com"))
    assert _change_password(admin, admin_id, {"password": "new-password-456"}).status_code == 400
    ok = _change_password(admin, admin_id, {"password": "new-password-456", "current_password": PASSWORD})
    assert ok.status_code == 200, ok.text


@pytest.mark.asyncio
async def test_non_password_update_does_not_need_current_or_revoke(test_db):
    uid = await _make_user(test_db, email="rename@example.com")
    token = _token(uid, "rename@example.com")
    client = _cookie_client(token)
    assert _change_password(client, uid, {"name": "Renamed"}).status_code == 200
    user = await test_db.users.find_one({"_id": ObjectId(uid)})
    assert "password_changed_at" not in user
    assert _cookie_client(token).get(SESSION_URL).status_code == 200


# --- S3: no session token reachable from JavaScript -------------------------------------------


@pytest.mark.asyncio
async def test_session_endpoint_returns_no_token(test_db):
    uid = await _make_user(test_db, email="notoken@example.com")
    response = _cookie_client(_token(uid, "notoken@example.com")).get(SESSION_URL)
    assert response.status_code == 200
    session = response.json()["session"]
    assert session["user"]["id"] == uid
    assert "apiAccessToken" not in session
    assert "eyJ" not in response.text  # no JWT anywhere in the body


@pytest.mark.asyncio
async def test_login_sets_cookie_but_returns_no_token(test_db):
    await _make_user(test_db, email="login-s3@example.com")
    response = TestClient(app).post(
        "/v0/account/auth/login", json={"email": "login-s3@example.com", "password": PASSWORD}
    )
    assert response.status_code == 200, response.text
    assert "token" not in response.json()
    assert "eyJ" not in response.text
    assert decode_session_jwt(_cookie_from(response))["exp"]


def test_post_session_endpoint_removed():
    """Turning an arbitrary JWT into a cookie is gone (it allowed session fixation)."""
    response = TestClient(app).post(SESSION_URL, json={"token": "x"})
    assert response.status_code == 405


# --- S6: CSRF check on cookie-authenticated changes -------------------------------------------


@pytest.mark.asyncio
async def test_cookie_change_without_csrf_header_rejected(test_db):
    uid = await _make_user(test_db, email="csrf1@example.com")
    client = _cookie_client(_token(uid, "csrf1@example.com"), csrf_header=False)
    response = _change_password(client, uid, {"name": "Changed"})
    assert response.status_code == 403
    assert "X-Requested-With" in response.json()["detail"]
    assert (await test_db.users.find_one({"_id": ObjectId(uid)}))["name"] == "csrf1"


@pytest.mark.asyncio
async def test_cookie_change_from_foreign_origin_rejected(test_db):
    uid = await _make_user(test_db, email="csrf2@example.com")
    client = _cookie_client(_token(uid, "csrf2@example.com"))
    response = _change_password(client, uid, {"name": "Changed"}, headers={"Origin": "https://evil.example"})
    assert response.status_code == 403
    assert "Cross-origin" in response.json()["detail"]


@pytest.mark.asyncio
async def test_cookie_change_from_site_origin_with_header_allowed(test_db, monkeypatch):
    monkeypatch.setenv("NEXTAUTH_URL", "https://docs.example.com")
    uid = await _make_user(test_db, email="csrf3@example.com")
    client = _cookie_client(_token(uid, "csrf3@example.com"))
    response = _change_password(client, uid, {"name": "Changed"}, headers={"Origin": "https://docs.example.com/"})
    assert response.status_code == 200, response.text


@pytest.mark.asyncio
async def test_cookie_get_needs_no_csrf_header(test_db):
    uid = await _make_user(test_db, email="csrf4@example.com")
    client = _cookie_client(_token(uid, "csrf4@example.com"), csrf_header=False)
    assert client.get(SESSION_URL).status_code == 200


@pytest.mark.asyncio
async def test_bearer_change_is_exempt_from_csrf(test_db):
    uid = await _make_user(test_db, email="csrf5@example.com")
    token = _token(uid, "csrf5@example.com")
    response = TestClient(app).put(
        f"/v0/account/users/{uid}", json={"name": "ViaBearer"}, headers={**_bearer(token), "Origin": "https://evil.example"}
    )
    assert response.status_code == 200, response.text


# --- S7: Secure flag from the configured site URL ---------------------------------------------


def _secure_flag(monkeypatch, site_url: str | None, *, scheme: str = "http", forwarded_proto: str | None = None) -> bool:
    from fastapi import Response
    from starlette.requests import Request

    from app.session_jwt import set_session_cookie

    if site_url is None:
        monkeypatch.delenv("NEXTAUTH_URL", raising=False)
    else:
        monkeypatch.setenv("NEXTAUTH_URL", site_url)
    headers = [(b"x-forwarded-proto", forwarded_proto.encode())] if forwarded_proto else []
    request = Request({"type": "http", "scheme": scheme, "path": "/", "headers": headers, "server": ("t", 80)})
    response = Response()
    set_session_cookie(response, request, "tok")
    return "secure" in response.headers["set-cookie"].lower()


def test_secure_cookie_follows_https_site_url(monkeypatch):
    assert _secure_flag(monkeypatch, "https://docs.example.com") is True


def test_http_site_url_ignores_forged_forwarded_proto(monkeypatch):
    assert _secure_flag(monkeypatch, "http://localhost:3000", forwarded_proto="https") is False


def test_https_site_url_secure_even_if_forwarded_proto_says_http(monkeypatch):
    assert _secure_flag(monkeypatch, "https://docs.example.com", forwarded_proto="http") is True


def test_without_site_url_uses_request_scheme(monkeypatch):
    assert _secure_flag(monkeypatch, None, scheme="https") is True
    assert _secure_flag(monkeypatch, None, scheme="http", forwarded_proto="https") is False


@pytest.mark.asyncio
async def test_password_change_with_legacy_cookie_keeps_the_new_cookie(test_db):
    """A legacy cookie's refresh must not overwrite the cookie minted by a password change (the
    refresh token predates the change, so it would sign the user out on the next request)."""
    uid = await _make_user(test_db, email="legacy-pw@example.com")
    await _set_legacy_cutoff(test_db, datetime.now(UTC) + timedelta(days=1))
    client = _cookie_client(_legacy_token(uid, "legacy-pw@example.com"))
    time.sleep(1.1)  # whole-second iat: the change must come strictly after any earlier token

    response = _change_password(client, uid, {"password": "new-password-456", "current_password": PASSWORD})
    assert response.status_code == 200, response.text

    session_cookies = [
        h for h in response.headers.get_list("set-cookie") if h.startswith(f"{SESSION_COOKIE_NAME}=")
    ]
    assert len(session_cookies) == 1, session_cookies
    new_cookie = _cookie_from(response)
    assert _cookie_client(new_cookie).get(SESSION_URL).status_code == 200
    # The browser keeps the last Set-Cookie; the client here does the same.
    assert client.get(SESSION_URL).status_code == 200
