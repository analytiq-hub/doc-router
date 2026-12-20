"""Phase 1b (docs/aws_marketplace_ami_plan.md): the bootstrap admin is asked for a new password at
first sign-in, and replacing the bootstrap password revokes the account's API tokens."""

import os
import secrets
from datetime import UTC, datetime

import bcrypt
import pytest
from bson import ObjectId
from fastapi.testclient import TestClient

import analytiq_data as ad
from app import startup
from app.main import app
from app.session_jwt import SESSION_COOKIE_NAME, mint_session_jwt

assert os.environ["ENV"] == "pytest"

BOOTSTRAP = "i-0123456789abcdef0"  # the AMI's initial password is the EC2 instance ID
NEW_PASSWORD = "a-much-better-password"


def _hash(password: str) -> str:
    return bcrypt.hashpw(password.encode(), bcrypt.gensalt(4)).decode()


async def _user(db, email: str, *, flagged: bool = True, sysadmin: bool = False) -> str:
    doc = {"email": email, "name": "U", "password": _hash(BOOTSTRAP), "email_verified": True, "created_at": datetime.now(UTC)}
    if flagged:
        doc["password_change_required"] = True
    if sysadmin:
        doc["system_role"] = "sysadmin"
    return str((await db.users.insert_one(doc)).inserted_id)


async def _token(db, user_id: str, team_id: str | None) -> None:
    token = f"{'doc_team' if team_id else 'acc'}_{secrets.token_urlsafe(16)}"
    await db.access_tokens.insert_one(
        {
            "user_id": user_id,
            "team_id": team_id,
            "name": "t",
            "token": ad.crypto.encrypt_secret(token),
            "fingerprint": ad.crypto.fingerprint_secret(token),
            "created_at": datetime.now(UTC),
            "lifetime": 0,
        }
    )


def _browser(user_id: str, email: str) -> TestClient:
    c = TestClient(app, headers={"X-Requested-With": "XMLHttpRequest"})
    c.cookies.set(SESSION_COOKIE_NAME, mint_session_jwt(user_id=user_id, user_name="U", email=email))
    return c


# --- startup -----------------------------------------------------------------------------------


@pytest.mark.asyncio
@pytest.mark.parametrize("flag,expected", [("true", True), ("1", True), ("", False), ("false", False)])
async def test_setup_admin_sets_flag_only_when_configured(test_db, monkeypatch, flag, expected):
    email = f"boot-{flag or 'unset'}@example.com"
    monkeypatch.setenv("ADMIN_EMAIL", email)
    monkeypatch.setenv("ADMIN_PASSWORD", BOOTSTRAP)
    monkeypatch.setenv("ADMIN_PASSWORD_CHANGE_REQUIRED", flag)
    await startup.setup_admin(ad.common.get_analytiq_client())
    admin = await test_db.users.find_one({"email": email})
    assert admin is not None and admin["system_role"] == "sysadmin"
    assert bool(admin.get("password_change_required")) is expected


@pytest.mark.asyncio
async def test_setup_admin_never_flags_an_existing_admin(test_db, monkeypatch):
    uid = await _user(test_db, "existing-admin@example.com", flagged=False, sysadmin=True)
    monkeypatch.setenv("ADMIN_EMAIL", "existing-admin@example.com")
    monkeypatch.setenv("ADMIN_PASSWORD", BOOTSTRAP)
    monkeypatch.setenv("ADMIN_PASSWORD_CHANGE_REQUIRED", "true")
    await startup.setup_admin(ad.common.get_analytiq_client())
    assert "password_change_required" not in await test_db.users.find_one({"_id": ObjectId(uid)})


@pytest.mark.asyncio
async def test_setup_admin_gives_an_unchanged_admin_this_servers_password(test_db, monkeypatch):
    # docrouter-restore onto a fresh instance: the admin was created with the old instance's ID.
    flagged = await _user(test_db, "restored-admin@example.com", sysadmin=True)
    monkeypatch.setenv("ADMIN_EMAIL", "restored-admin@example.com")
    monkeypatch.setenv("ADMIN_PASSWORD", "i-0fedcba9876543210")
    monkeypatch.setenv("ADMIN_PASSWORD_CHANGE_REQUIRED", "true")
    await startup.setup_admin(ad.common.get_analytiq_client())
    admin = await test_db.users.find_one({"_id": ObjectId(flagged)})
    assert bcrypt.checkpw(b"i-0fedcba9876543210", admin["password"].encode())
    assert admin["password_change_required"] is True

    # A changed password is the admin's: it stays.
    changed = await _user(test_db, "changed-admin@example.com", flagged=False, sysadmin=True)
    monkeypatch.setenv("ADMIN_EMAIL", "changed-admin@example.com")
    await startup.setup_admin(ad.common.get_analytiq_client())
    admin = await test_db.users.find_one({"_id": ObjectId(changed)})
    assert bcrypt.checkpw(BOOTSTRAP.encode(), admin["password"].encode())


# --- session reports the flag; nothing is blocked -------------------------------------------------


@pytest.mark.asyncio
async def test_session_and_login_report_the_flag(test_db):
    uid = await _user(test_db, "flagged@example.com")
    session = _browser(uid, "flagged@example.com").get("/v0/account/auth/session").json()["session"]
    assert session["user"]["passwordChangeRequired"] is True

    login = TestClient(app).post("/v0/account/auth/login", json={"email": "flagged@example.com", "password": BOOTSTRAP})
    assert login.status_code == 200 and login.json()["user"]["password_change_required"] is True


@pytest.mark.asyncio
async def test_unflagged_session_reports_false(test_db):
    uid = await _user(test_db, "normal@example.com", flagged=False)
    session = _browser(uid, "normal@example.com").get("/v0/account/auth/session").json()["session"]
    assert session["user"]["passwordChangeRequired"] is False


@pytest.mark.asyncio
async def test_flag_does_not_block_api_calls(test_db):
    """By design the backend asks, it does not block (the UI enforces the change)."""
    uid = await _user(test_db, "noblock@example.com", sysadmin=True)
    c = _browser(uid, "noblock@example.com")
    assert c.get("/v0/account/users").status_code == 200
    assert c.post("/v0/account/access_tokens", json={"name": "t", "lifetime": 0}).status_code == 200


# --- replacing the bootstrap password --------------------------------------------------------------


@pytest.mark.asyncio
async def test_own_change_clears_flag_and_revokes_all_api_tokens(test_db):
    uid = await _user(test_db, "owner@example.com", sysadmin=True)
    other = await _user(test_db, "bystander@example.com", flagged=False)
    team_id = str(ObjectId())
    await _token(test_db, uid, None)
    await _token(test_db, uid, team_id)
    await _token(test_db, other, team_id)

    r = _browser(uid, "owner@example.com").put(
        f"/v0/account/users/{uid}", json={"password": NEW_PASSWORD, "current_password": BOOTSTRAP}
    )
    assert r.status_code == 200, r.text
    assert "password_change_required" not in await test_db.users.find_one({"_id": ObjectId(uid)})
    assert await test_db.access_tokens.count_documents({"user_id": uid}) == 0
    assert await test_db.access_tokens.count_documents({"user_id": other}) == 1  # others untouched


@pytest.mark.asyncio
async def test_later_password_changes_keep_api_tokens(test_db):
    uid = await _user(test_db, "later@example.com", flagged=False, sysadmin=True)
    await _token(test_db, uid, None)
    r = _browser(uid, "later@example.com").put(
        f"/v0/account/users/{uid}", json={"password": NEW_PASSWORD, "current_password": BOOTSTRAP}
    )
    assert r.status_code == 200, r.text
    assert await test_db.access_tokens.count_documents({"user_id": uid}) == 1


@pytest.mark.asyncio
async def test_sysadmin_reset_of_bootstrap_password_also_clears_and_revokes(test_db):
    target = await _user(test_db, "target-1b@example.com")
    admin = await _user(test_db, "admin-1b@example.com", flagged=False, sysadmin=True)
    await _token(test_db, target, None)
    r = _browser(admin, "admin-1b@example.com").put(f"/v0/account/users/{target}", json={"password": NEW_PASSWORD})
    assert r.status_code == 200, r.text
    assert "password_change_required" not in await test_db.users.find_one({"_id": ObjectId(target)})
    assert await test_db.access_tokens.count_documents({"user_id": target}) == 0


@pytest.mark.asyncio
async def test_failed_change_keeps_flag_and_tokens(test_db):
    uid = await _user(test_db, "wrongpw@example.com", sysadmin=True)
    await _token(test_db, uid, None)
    r = _browser(uid, "wrongpw@example.com").put(
        f"/v0/account/users/{uid}", json={"password": NEW_PASSWORD, "current_password": "not-it"}
    )
    assert r.status_code == 400
    assert (await test_db.users.find_one({"_id": ObjectId(uid)}))["password_change_required"] is True
    assert await test_db.access_tokens.count_documents({"user_id": uid}) == 1


@pytest.mark.asyncio
async def test_name_change_does_not_clear_flag(test_db):
    uid = await _user(test_db, "rename-1b@example.com")
    r = _browser(uid, "rename-1b@example.com").put(f"/v0/account/users/{uid}", json={"name": "New Name"})
    assert r.status_code == 200, r.text
    assert (await test_db.users.find_one({"_id": ObjectId(uid)}))["password_change_required"] is True


@pytest.mark.asyncio
async def test_after_change_session_no_longer_flagged(test_db):
    uid = await _user(test_db, "after@example.com")
    c = _browser(uid, "after@example.com")
    r = c.put(f"/v0/account/users/{uid}", json={"password": NEW_PASSWORD, "current_password": BOOTSTRAP})
    assert r.status_code == 200, r.text
    assert c.get("/v0/account/auth/session").json()["session"]["user"]["passwordChangeRequired"] is False
