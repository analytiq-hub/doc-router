"""Phase 0 S10: API token controls (docs/aws_marketplace_ami_plan.md). Account-level tokens are for
sysadmins only (no backward compatibility: other users' account tokens stop working and a
migration deletes them), expired tokens are refused, and team admins can list and revoke members'
team tokens."""

import os
import secrets
from datetime import UTC, datetime, timedelta

import pytest
from bson import ObjectId
from fastapi.testclient import TestClient

import analytiq_data as ad
from analytiq_data.migrations.migration import RestrictAccountTokensToSysadminsMigration
from app.main import app
from app.session_jwt import mint_session_jwt

pytestmark = pytest.mark.ci  # uv run tests ci: representative fast sample

assert os.environ["ENV"] == "pytest"


def _bearer(token: str) -> dict:
    return {"Authorization": f"Bearer {token}"}


async def _user(db, email: str, *, sysadmin: bool = False) -> str:
    doc = {"email": email, "name": email.split("@")[0], "email_verified": True, "created_at": datetime.now(UTC)}
    if sysadmin:
        doc["system_role"] = "sysadmin"
    return str((await db.users.insert_one(doc)).inserted_id)


def _session(user_id: str, email: str) -> str:
    return mint_session_jwt(user_id=user_id, user_name=email.split("@")[0], email=email)


async def _insert_token(
    db, user_id: str, team_id: str | None, *, lifetime: int = 0, age_days: int = 0, field: str = "team_id"
) -> str:
    token = f"{'doc_team' if team_id else 'acc'}_{secrets.token_urlsafe(32)}"
    await db.access_tokens.insert_one(
        {
            "user_id": user_id,
            field: team_id,
            "name": "t",
            "token": ad.crypto.encrypt_secret(token),
            "fingerprint": ad.crypto.fingerprint_secret(token),
            "created_at": datetime.now(UTC) - timedelta(days=age_days),
            "lifetime": lifetime,
        }
    )
    return token


# --- account tokens: sysadmins only -------------------------------------------------------------


@pytest.mark.asyncio
async def test_non_sysadmin_cannot_create_account_token(test_db):
    uid = await _user(test_db, "plain-s10@example.com")
    r = TestClient(app).post(
        "/v0/account/access_tokens", json={"name": "mine", "lifetime": 0}, headers=_bearer(_session(uid, "plain-s10@example.com"))
    )
    assert r.status_code == 403
    assert await test_db.access_tokens.count_documents({"user_id": uid}) == 0


@pytest.mark.asyncio
async def test_sysadmin_creates_and_uses_account_token(test_db):
    uid = await _user(test_db, "sys-s10@example.com", sysadmin=True)
    c = TestClient(app)
    r = c.post("/v0/account/access_tokens", json={"name": "ops", "lifetime": 0}, headers=_bearer(_session(uid, "sys-s10@example.com")))
    assert r.status_code == 200, r.text
    assert c.get("/v0/account/users", headers=_bearer(r.json()["token"])).status_code == 200


@pytest.mark.asyncio
async def test_existing_non_sysadmin_account_token_is_refused(test_db):
    uid = await _user(test_db, "legacy-acc@example.com")
    token = await _insert_token(test_db, uid, None)
    c = TestClient(app)
    r = c.get("/v0/account/users", headers=_bearer(token))
    assert r.status_code == 401 and "sysadmins only" in r.json()["detail"]
    assert c.get("/v0/account/users", headers={"X-Api-Key": token}).status_code == 401
    assert c.get("/v0/account/token/team", params={"token": token}).status_code == 401


@pytest.mark.asyncio
async def test_demoted_sysadmin_account_token_stops_working(test_db):
    uid = await _user(test_db, "demoted@example.com", sysadmin=True)
    token = await _insert_token(test_db, uid, None)
    c = TestClient(app)
    assert c.get("/v0/account/users", headers=_bearer(token)).status_code == 200
    await test_db.users.update_one({"_id": ObjectId(uid)}, {"$unset": {"system_role": ""}})
    assert c.get("/v0/account/users", headers=_bearer(token)).status_code == 401


@pytest.mark.asyncio
async def test_expired_tokens_are_refused(test_db, team_and_users):
    sys_id = await _user(test_db, "sys-exp@example.com", sysadmin=True)
    expired_account = await _insert_token(test_db, sys_id, None, lifetime=1, age_days=2)
    live_account = await _insert_token(test_db, sys_id, None, lifetime=30, age_days=2)
    team_id = team_and_users["team_id"]
    expired_team = await _insert_token(test_db, team_and_users["member"]["id"], team_id, lifetime=1, age_days=2)
    c = TestClient(app)
    assert c.get("/v0/account/users", headers=_bearer(expired_account)).status_code == 401
    assert c.get("/v0/account/users", headers=_bearer(live_account)).status_code == 200
    r = c.get(f"/v0/teams/{team_id}/access_tokens", headers=_bearer(expired_team))
    assert r.status_code == 401 and "expired" in r.json()["detail"]


# --- team tokens: admins list and revoke members' tokens -----------------------------------------


@pytest.mark.asyncio
async def test_member_lists_only_own_team_tokens(test_db, team_and_users):
    team_id = team_and_users["team_id"]
    member = team_and_users["member"]
    r = TestClient(app).get(f"/v0/teams/{team_id}/access_tokens", headers=_bearer(member["session_token"]))
    assert r.status_code == 200
    assert {t["user_id"] for t in r.json()["access_tokens"]} == {member["id"]}


@pytest.mark.asyncio
async def test_member_cannot_list_all_members_tokens(test_db, team_and_users):
    team_id = team_and_users["team_id"]
    r = TestClient(app).get(
        f"/v0/teams/{team_id}/access_tokens", params={"all_members": "true"}, headers=_bearer(team_and_users["member"]["session_token"])
    )
    assert r.status_code == 403


@pytest.mark.asyncio
async def test_team_admin_lists_all_members_tokens_with_owner(test_db, team_and_users):
    team_id = team_and_users["team_id"]
    r = TestClient(app).get(
        f"/v0/teams/{team_id}/access_tokens", params={"all_members": "true"}, headers=_bearer(team_and_users["admin"]["session_token"])
    )
    assert r.status_code == 200, r.text
    tokens = r.json()["access_tokens"]
    by_user = {t["user_id"]: t for t in tokens}
    assert team_and_users["member"]["id"] in by_user and team_and_users["admin"]["id"] in by_user
    assert by_user[team_and_users["member"]["id"]]["user_email"] == "team-member@example.com"
    assert all(len(t["token"]) <= 10 for t in tokens)  # previews only, never the token


@pytest.mark.asyncio
async def test_team_admin_revokes_a_members_token(test_db, team_and_users):
    team_id = team_and_users["team_id"]
    member_token_doc = await test_db.access_tokens.find_one({"user_id": team_and_users["member"]["id"], "team_id": team_id})
    c = TestClient(app)
    r = c.delete(f"/v0/teams/{team_id}/access_tokens/{member_token_doc['_id']}", headers=_bearer(team_and_users["admin"]["session_token"]))
    assert r.status_code == 200, r.text
    assert c.get(f"/v0/teams/{team_id}/access_tokens", headers=_bearer(team_and_users["member"]["token"])).status_code == 401


@pytest.mark.asyncio
async def test_member_cannot_revoke_someone_elses_token(test_db, team_and_users):
    team_id = team_and_users["team_id"]
    admin_token_doc = await test_db.access_tokens.find_one({"user_id": team_and_users["admin"]["id"], "team_id": team_id})
    r = TestClient(app).delete(
        f"/v0/teams/{team_id}/access_tokens/{admin_token_doc['_id']}", headers=_bearer(team_and_users["member"]["session_token"])
    )
    assert r.status_code == 404
    assert await test_db.access_tokens.find_one({"_id": admin_token_doc["_id"]}) is not None


@pytest.mark.asyncio
async def test_member_revokes_own_token(test_db, team_and_users):
    team_id = team_and_users["team_id"]
    doc = await test_db.access_tokens.find_one({"user_id": team_and_users["member"]["id"], "team_id": team_id})
    r = TestClient(app).delete(f"/v0/teams/{team_id}/access_tokens/{doc['_id']}", headers=_bearer(team_and_users["member"]["session_token"]))
    assert r.status_code == 200


@pytest.mark.asyncio
async def test_sysadmin_revokes_any_team_token(test_db, team_and_users):
    team_id = team_and_users["team_id"]
    sys_id = await _user(test_db, "sys-revoke@example.com", sysadmin=True)
    doc = await test_db.access_tokens.find_one({"user_id": team_and_users["member"]["id"], "team_id": team_id})
    r = TestClient(app).delete(f"/v0/teams/{team_id}/access_tokens/{doc['_id']}", headers=_bearer(_session(sys_id, "sys-revoke@example.com")))
    assert r.status_code == 200, r.text


# --- migration ---------------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_migration_deletes_non_sysadmin_account_tokens_and_expired_tokens(test_db):
    sys_id = await _user(test_db, "sys-mig@example.com", sysadmin=True)
    plain_id = await _user(test_db, "plain-mig@example.com")
    team_id = str(ObjectId())
    keep_sys = await _insert_token(test_db, sys_id, None, field="organization_id")
    keep_team = await _insert_token(test_db, plain_id, team_id, lifetime=30, age_days=1, field="organization_id")
    drop_plain_acc = await _insert_token(test_db, plain_id, None, field="organization_id")
    drop_expired_team = await _insert_token(test_db, plain_id, team_id, lifetime=1, age_days=3, field="organization_id")
    drop_expired_sys = await _insert_token(test_db, sys_id, None, lifetime=2, age_days=5, field="organization_id")

    assert await RestrictAccountTokensToSysadminsMigration().up(test_db) is True

    remaining = {
        ad.crypto.decrypt_secret(t["token"]) async for t in test_db.access_tokens.find({"user_id": {"$in": [sys_id, plain_id]}})
    }
    assert remaining == {keep_sys, keep_team}
    assert not remaining & {drop_plain_acc, drop_expired_team, drop_expired_sys}
