"""Changing your own email address (Phase 1a, docs/aws_marketplace_ami_plan.md): current password
required, address must be unused; with email configured the change waits for a confirmation link
sent to the new address, without email it applies at once."""

import os
from datetime import UTC, datetime, timedelta
from unittest.mock import AsyncMock, patch

import bcrypt
import pytest
from bson import ObjectId
from fastapi.testclient import TestClient

import analytiq_data as ad
from app.main import app
from app.session_jwt import mint_session_jwt

assert os.environ["ENV"] == "pytest"

PASSWORD = "current-password-1"
URL = "/v0/account/auth/email-change"


@pytest.fixture(autouse=True)
def _no_email(monkeypatch):
    for name in ("EMAIL_TRANSPORT", "SES_FROM_EMAIL", "SMTP_HOST"):
        monkeypatch.delenv(name, raising=False)


async def _user(db, email="admin", *, password=PASSWORD, verified=True) -> tuple[str, dict]:
    doc = {"email": email, "name": "U", "email_verified": verified, "created_at": datetime.now(UTC)}
    if password is not None:
        doc["password"] = bcrypt.hashpw(password.encode(), bcrypt.gensalt(4)).decode()
    uid = str((await db.users.insert_one(doc)).inserted_id)
    headers = {"Authorization": f"Bearer {mint_session_jwt(user_id=uid, user_name='U', email=email)}"}
    return uid, headers


async def _enable_smtp(db):
    await ad.cloud.save_smtp_config(db, {"host": "smtp.example.com", "from_email": "noreply@example.com"}, password="pw")


# --- validation ---------------------------------------------------------------------------------


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "body,detail",
    [
        ({"new_email": "not-an-email", "current_password": PASSWORD}, "valid email"),
        ({"new_email": "admin", "current_password": PASSWORD}, "valid email"),
        ({"new_email": "real@example.com"}, "current password"),
        ({"new_email": "real@example.com", "current_password": "wrong"}, "current password"),
    ],
)
async def test_rejects_bad_requests(test_db, body, detail):
    _, headers = await _user(test_db)
    r = TestClient(app).post(URL, json=body, headers=headers)
    assert r.status_code == 400 and detail in r.json()["detail"]


@pytest.mark.asyncio
async def test_rejects_address_used_by_another_account(test_db):
    await _user(test_db, "taken@example.com")
    _, headers = await _user(test_db)
    r = TestClient(app).post(URL, json={"new_email": "taken@example.com", "current_password": PASSWORD}, headers=headers)
    assert r.status_code == 400 and "already uses" in r.json()["detail"]


@pytest.mark.asyncio
async def test_rejects_same_address(test_db):
    _, headers = await _user(test_db, "me@example.com")
    r = TestClient(app).post(URL, json={"new_email": "me@example.com", "current_password": PASSWORD}, headers=headers)
    assert r.status_code == 400 and "already your email" in r.json()["detail"]


# --- without email: applied at once --------------------------------------------------------------


@pytest.mark.asyncio
async def test_without_email_change_applies_at_once_and_sign_in_uses_it(test_db):
    uid, headers = await _user(test_db)
    c = TestClient(app)
    r = c.post(URL, json={"new_email": "real@example.com", "current_password": PASSWORD}, headers=headers)
    assert r.status_code == 200, r.text
    assert r.json() == {"status": "changed", "email": "real@example.com", "pending_email": None}
    user = await test_db.users.find_one({"_id": ObjectId(uid)})
    assert user["email"] == "real@example.com" and user["email_verified"] is True
    assert c.get("/v0/account/auth/session", headers=headers).json()["session"]["user"]["email"] == "real@example.com"
    assert c.post("/v0/account/auth/login", json={"email": "real@example.com", "password": PASSWORD}).status_code == 200
    assert c.post("/v0/account/auth/login", json={"email": "admin", "password": PASSWORD}).status_code == 401


@pytest.mark.asyncio
async def test_oauth_only_account_needs_no_password(test_db):
    uid, headers = await _user(test_db, "oauth@example.com", password=None)
    r = TestClient(app).post(URL, json={"new_email": "oauth2@example.com"}, headers=headers)
    assert r.status_code == 200, r.text
    assert (await test_db.users.find_one({"_id": ObjectId(uid)}))["email"] == "oauth2@example.com"


# --- with email: pending until confirmed ---------------------------------------------------------


async def _request_pending(db, headers, new_email="real@example.com") -> str:
    with patch("app.email_utils.send_email", new_callable=AsyncMock) as send:
        r = TestClient(app).post(URL, json={"new_email": new_email, "current_password": PASSWORD}, headers=headers)
    assert r.status_code == 200, r.text
    send.assert_called_once()
    assert send.call_args.kwargs["to_email"] == new_email
    assert "/auth/confirm-email-change?token=emc_" in send.call_args.kwargs["content"]
    return (await db.email_changes.find_one({"new_email": new_email}))["token"]


@pytest.mark.asyncio
async def test_with_email_old_address_stays_until_confirmed(test_db):
    await _enable_smtp(test_db)
    uid, headers = await _user(test_db)
    token = await _request_pending(test_db, headers)

    user = await test_db.users.find_one({"_id": ObjectId(uid)})
    assert user["email"] == "admin"  # unchanged while pending
    c = TestClient(app)
    assert c.post("/v0/account/auth/login", json={"email": "admin", "password": PASSWORD}).status_code == 200

    r = c.post(f"{URL}/confirm", json={"token": token})
    assert r.status_code == 200 and r.json()["email"] == "real@example.com"
    user = await test_db.users.find_one({"_id": ObjectId(uid)})
    assert user["email"] == "real@example.com" and user["email_verified"] is True
    assert await test_db.email_changes.count_documents({"user_id": uid}) == 0


@pytest.mark.asyncio
async def test_pending_response_shape(test_db):
    await _enable_smtp(test_db)
    _, headers = await _user(test_db)
    with patch("app.email_utils.send_email", new_callable=AsyncMock):
        r = TestClient(app).post(URL, json={"new_email": "real@example.com", "current_password": PASSWORD}, headers=headers)
    assert r.json() == {"status": "pending", "email": "admin", "pending_email": "real@example.com"}


@pytest.mark.asyncio
async def test_new_request_replaces_the_pending_one(test_db):
    await _enable_smtp(test_db)
    uid, headers = await _user(test_db)
    first = await _request_pending(test_db, headers, "first@example.com")
    await _request_pending(test_db, headers, "second@example.com")
    assert await test_db.email_changes.count_documents({"user_id": uid}) == 1
    assert TestClient(app).post(f"{URL}/confirm", json={"token": first}).status_code == 400


@pytest.mark.asyncio
async def test_confirm_token_is_single_use(test_db):
    await _enable_smtp(test_db)
    _, headers = await _user(test_db)
    token = await _request_pending(test_db, headers)
    c = TestClient(app)
    assert c.post(f"{URL}/confirm", json={"token": token}).status_code == 200
    assert c.post(f"{URL}/confirm", json={"token": token}).status_code == 400


@pytest.mark.asyncio
async def test_expired_confirmation_is_refused(test_db):
    await _enable_smtp(test_db)
    uid, headers = await _user(test_db)
    token = await _request_pending(test_db, headers)
    await test_db.email_changes.update_one({"token": token}, {"$set": {"expires_at": datetime.now(UTC) - timedelta(minutes=1)}})
    r = TestClient(app).post(f"{URL}/confirm", json={"token": token})
    assert r.status_code == 400 and "expired" in r.json()["detail"]
    assert (await test_db.users.find_one({"_id": ObjectId(uid)}))["email"] == "admin"


@pytest.mark.asyncio
async def test_address_taken_before_confirmation_is_refused(test_db):
    await _enable_smtp(test_db)
    uid, headers = await _user(test_db)
    token = await _request_pending(test_db, headers)
    await _user(test_db, "real@example.com")  # someone else registers it meanwhile
    r = TestClient(app).post(f"{URL}/confirm", json={"token": token})
    assert r.status_code == 400 and "already uses" in r.json()["detail"]
    assert (await test_db.users.find_one({"_id": ObjectId(uid)}))["email"] == "admin"


@pytest.mark.asyncio
async def test_send_failure_leaves_nothing_pending(test_db):
    await _enable_smtp(test_db)
    uid, headers = await _user(test_db)
    with patch("app.email_utils.send_email", new_callable=AsyncMock, side_effect=Exception("smtp down")):
        r = TestClient(app).post(URL, json={"new_email": "real@example.com", "current_password": PASSWORD}, headers=headers)
    assert r.status_code == 500
    assert await test_db.email_changes.count_documents({"user_id": uid}) == 0
    assert (await test_db.users.find_one({"_id": ObjectId(uid)}))["email"] == "admin"


def test_bad_token_is_refused(test_db):
    assert TestClient(app).post(f"{URL}/confirm", json={"token": "emc_nope"}).status_code == 400


@pytest.mark.asyncio
async def test_cookie_request_needs_csrf_header(test_db):
    from app.session_jwt import SESSION_COOKIE_NAME

    uid, _ = await _user(test_db)
    c = TestClient(app)
    c.cookies.set(SESSION_COOKIE_NAME, mint_session_jwt(user_id=uid, user_name="U", email="admin"))
    r = c.post(URL, json={"new_email": "real@example.com", "current_password": PASSWORD})
    assert r.status_code == 403
