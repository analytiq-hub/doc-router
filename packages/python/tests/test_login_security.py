"""Phase 0 security fixes: login throttling (S8) and the backend password policy (S9).
See docs/aws_marketplace_ami_plan.md."""

import os
from datetime import UTC, datetime, timedelta

import bcrypt
import pytest
from fastapi import HTTPException
from fastapi.testclient import TestClient

from app import login_throttle
from app.main import app
from app.password_policy import password_problem, validate_password
from app.session_jwt import mint_session_jwt, SESSION_COOKIE_NAME

pytestmark = pytest.mark.ci  # uv run tests ci: representative fast sample

assert os.environ["ENV"] == "pytest"

LOGIN_URL = "/v0/account/auth/login"
PASSWORD = "correct-horse-1"


def _hash(password: str) -> str:
    return bcrypt.hashpw(password.encode("utf-8"), bcrypt.gensalt(4)).decode("utf-8")


async def _make_user(db, email: str, *, verified: bool = True, sysadmin: bool = False) -> str:
    doc = {
        "email": email,
        "name": email.split("@")[0],
        "password": _hash(PASSWORD),
        "email_verified": verified,
        "created_at": datetime.now(UTC),
    }
    if sysadmin:
        doc["system_role"] = "sysadmin"
    return str((await db.users.insert_one(doc)).inserted_id)


def _login(email: str, password: str, *, ip: str = "203.0.113.7"):
    return TestClient(app).post(LOGIN_URL, json={"email": email, "password": password}, headers={"X-Real-IP": ip})


@pytest.fixture(autouse=True)
def _throttle_env(monkeypatch):
    for name in ("LOGIN_MAX_FAILURES_PER_EMAIL", "LOGIN_MAX_FAILURES_PER_IP", "LOGIN_THROTTLE_WINDOW_MINUTES"):
        monkeypatch.delenv(name, raising=False)


# --- S8: login throttling -------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_unknown_email_and_wrong_password_answer_the_same(test_db):
    await _make_user(test_db, "known@example.com")
    unknown = _login("nobody@example.com", PASSWORD)
    wrong = _login("known@example.com", "wrong-password")
    assert unknown.status_code == wrong.status_code == 401
    assert unknown.json()["detail"] == wrong.json()["detail"] == "Invalid email or password"


@pytest.mark.asyncio
async def test_unverified_account_not_revealed_without_the_right_password(test_db):
    await _make_user(test_db, "unverified-s8@example.com", verified=False)
    wrong = _login("unverified-s8@example.com", "wrong-password")
    assert wrong.json()["detail"] == "Invalid email or password"
    right = _login("unverified-s8@example.com", PASSWORD)
    assert right.status_code == 401 and "verify" in right.json()["detail"].lower()


@pytest.mark.asyncio
async def test_sixth_failure_for_an_email_is_throttled_even_with_the_right_password(test_db):
    await _make_user(test_db, "target-s8@example.com")
    for i in range(5):
        assert _login("target-s8@example.com", f"guess-{i}", ip=f"198.51.100.{i}").status_code == 401
    blocked = _login("target-s8@example.com", PASSWORD, ip="198.51.100.99")
    assert blocked.status_code == 429
    retry_after = int(blocked.headers["Retry-After"])
    assert 0 < retry_after <= 15 * 60
    assert "Too many" in blocked.json()["detail"]


@pytest.mark.asyncio
async def test_successful_login_clears_the_email_failures(test_db):
    await _make_user(test_db, "recover@example.com")
    for i in range(4):
        _login("recover@example.com", f"guess-{i}")
    assert _login("recover@example.com", PASSWORD).status_code == 200
    assert await test_db[login_throttle.COLLECTION].count_documents({"key": "email:recover@example.com"}) == 0
    for i in range(4):  # a fresh budget after the success
        assert _login("recover@example.com", f"again-{i}").status_code == 401
    assert _login("recover@example.com", PASSWORD).status_code == 200


@pytest.mark.asyncio
async def test_email_key_is_case_insensitive(test_db, monkeypatch):
    monkeypatch.setenv("LOGIN_MAX_FAILURES_PER_EMAIL", "2")
    _login("Case@Example.com", "x-1")
    _login("case@example.COM", "x-2")
    assert _login("CASE@example.com", "x-3").status_code == 429


@pytest.mark.asyncio
async def test_one_ip_spraying_many_emails_is_throttled(test_db, monkeypatch):
    monkeypatch.setenv("LOGIN_MAX_FAILURES_PER_IP", "3")
    for i in range(3):
        assert _login(f"user{i}@example.com", "spray", ip="192.0.2.50").status_code == 401
    assert _login("user9@example.com", "spray", ip="192.0.2.50").status_code == 429
    assert _login("user9@example.com", "spray", ip="192.0.2.51").status_code == 401  # other IP


@pytest.mark.asyncio
async def test_failures_outside_the_window_do_not_count(test_db):
    old = datetime.now(UTC) - timedelta(minutes=16)
    await test_db[login_throttle.COLLECTION].insert_many(
        [{"key": "email:old@example.com", "created_at": old, "expires_at": old} for _ in range(10)]
    )
    await _make_user(test_db, "old@example.com")
    assert _login("old@example.com", PASSWORD).status_code == 200


@pytest.mark.asyncio
async def test_failure_rows_expire_via_ttl_field(test_db):
    _login("ttl@example.com", "nope")
    row = await test_db[login_throttle.COLLECTION].find_one({"key": "email:ttl@example.com"})
    expires = row["expires_at"].replace(tzinfo=UTC)
    assert timedelta(minutes=14) < expires - datetime.now(UTC) <= timedelta(minutes=15)


def test_client_ip_prefers_x_real_ip():
    from starlette.requests import Request

    scope = {"type": "http", "path": "/", "headers": [(b"x-real-ip", b"203.0.113.9")], "client": ("10.0.0.2", 1234)}
    assert login_throttle.client_ip(Request(scope)) == "203.0.113.9"
    scope["headers"] = []
    assert login_throttle.client_ip(Request(scope)) == "10.0.0.2"


@pytest.mark.asyncio
async def test_unknown_email_costs_a_bcrypt_check(test_db, monkeypatch):
    """No fast path for unknown emails (response time would reveal which accounts exist)."""
    calls = []
    real = bcrypt.checkpw
    monkeypatch.setattr(bcrypt, "checkpw", lambda pw, h: calls.append(1) or real(pw, h))
    _login("ghost@example.com", "whatever-pw")
    assert calls, "bcrypt.checkpw should run for an unknown email too"


# --- S9: password policy --------------------------------------------------------------------------


@pytest.mark.parametrize(
    "password,ok",
    [("short", False), ("1234567", False), ("12345678", True), ("x" * 72, True), ("x" * 73, False), ("é" * 37, False)],
)
def test_password_rules(password, ok):
    assert (password_problem(password) is None) is ok
    if not ok:
        with pytest.raises(HTTPException) as e:
            validate_password(password)
        assert e.value.status_code == 400


def test_register_rejects_short_password(test_db, monkeypatch):
    # Registration needs email (403 otherwise, Phase 1a): turn it on regardless of the local .env.
    monkeypatch.delenv("EMAIL_TRANSPORT", raising=False)
    monkeypatch.delenv("SMTP_HOST", raising=False)
    monkeypatch.setenv("SES_FROM_EMAIL", "noreply@example.com")
    r = TestClient(app).post("/v0/account/auth/register", json={"email": "s9@example.com", "password": "short", "name": "S9"})
    assert r.status_code == 400 and "at least 8" in r.json()["detail"]


@pytest.mark.asyncio
async def test_admin_create_user_rejects_short_password(test_db):
    admin_id = await _make_user(test_db, "admin-s9@example.com", sysadmin=True)
    token = mint_session_jwt(user_id=admin_id, user_name="admin", email="admin-s9@example.com")
    r = TestClient(app).post(
        "/v0/account/users",
        json={"email": "new-s9@example.com", "name": "New", "password": "short"},
        headers={"Authorization": f"Bearer {token}"},
    )
    assert r.status_code == 400 and "at least 8" in r.json()["detail"]
    assert await test_db.users.find_one({"email": "new-s9@example.com"}) is None


@pytest.mark.asyncio
async def test_password_change_and_admin_reset_reject_short_password(test_db):
    admin_id = await _make_user(test_db, "admin2-s9@example.com", sysadmin=True)
    user_id = await _make_user(test_db, "user-s9@example.com")
    c = TestClient(app, headers={"X-Requested-With": "XMLHttpRequest"})

    c.cookies.set(SESSION_COOKIE_NAME, mint_session_jwt(user_id=user_id, user_name="u", email="user-s9@example.com"))
    own = c.put(f"/v0/account/users/{user_id}", json={"password": "short", "current_password": PASSWORD})
    assert own.status_code == 400

    c.cookies.set(SESSION_COOKIE_NAME, mint_session_jwt(user_id=admin_id, user_name="a", email="admin2-s9@example.com"))
    reset = c.put(f"/v0/account/users/{user_id}", json={"password": "short"})
    assert reset.status_code == 400
    stored = (await test_db.users.find_one({"email": "user-s9@example.com"}))["password"]
    assert bcrypt.checkpw(PASSWORD.encode(), stored.encode())


@pytest.mark.asyncio
async def test_invitation_accept_rejects_short_password(test_db):
    await test_db.invitations.insert_one(
        {
            "email": "invitee-s9@example.com",
            "token": "tok-s9",
            "status": "pending",
            "expires": datetime.now(UTC) + timedelta(days=1),
            "created_at": datetime.now(UTC),
        }
    )
    r = TestClient(app).post("/v0/account/email/invitations/tok-s9/accept", json={"name": "Inv", "password": "short"})
    assert r.status_code == 400 and "at least 8" in r.json()["detail"]
    assert await test_db.users.find_one({"email": "invitee-s9@example.com"}) is None
