"""DEPLOYMENT_MODE=aws-marketplace: every team is enterprise, no credit limit, no plans."""

from datetime import UTC, datetime
from uuid import uuid4

import pytest
from bson import ObjectId

from app import deployment
from app.routes.payments import (
    CREDIT_CONFIG,
    SPUCreditException,
    check_payment_limits,
    sync_payments_customer,
)
from tests.conftest_utils import client, get_auth_headers

pytestmark = pytest.mark.ci  # uv run tests ci: representative fast sample

MARKETPLACE = "aws-marketplace"


@pytest.fixture
def marketplace(monkeypatch):
    monkeypatch.setenv("DEPLOYMENT_MODE", MARKETPLACE)


def _name() -> str:
    return f"team-{uuid4().hex[:10]}"


def test_mode_helpers(monkeypatch):
    monkeypatch.delenv("DEPLOYMENT_MODE", raising=False)
    assert deployment.deployment_mode() == "default"
    assert deployment.default_team_type() == "individual"
    assert deployment.allowed_team_types() == ["individual", "business", "enterprise"]

    monkeypatch.setenv("DEPLOYMENT_MODE", "AWS-Marketplace ")
    assert deployment.is_aws_marketplace()
    assert deployment.default_team_type() == "enterprise"
    assert deployment.allowed_team_types() == ["enterprise"]

    monkeypatch.setenv("DEPLOYMENT_MODE", "something-else")
    assert deployment.deployment_mode() == "default"


@pytest.mark.asyncio
async def test_capabilities_report_mode(test_db, monkeypatch):
    monkeypatch.delenv("DEPLOYMENT_MODE", raising=False)
    assert client.get("/v0/account/auth/capabilities").json()["deployment_mode"] == "default"
    monkeypatch.setenv("DEPLOYMENT_MODE", MARKETPLACE)
    assert client.get("/v0/account/auth/capabilities").json()["deployment_mode"] == MARKETPLACE


@pytest.mark.asyncio
async def test_create_team_defaults(test_db, mock_auth, monkeypatch):
    monkeypatch.delenv("DEPLOYMENT_MODE", raising=False)
    r = client.post("/v0/account/teams", json={"name": _name()}, headers=get_auth_headers())
    assert r.status_code == 200, r.text
    assert r.json()["type"] == "individual"

    monkeypatch.setenv("DEPLOYMENT_MODE", MARKETPLACE)
    r = client.post("/v0/account/teams", json={"name": _name()}, headers=get_auth_headers())
    assert r.status_code == 200, r.text
    assert r.json()["type"] == "enterprise"


@pytest.mark.asyncio
async def test_marketplace_refuses_other_types(test_db, mock_auth, marketplace):
    for t in ("individual", "business"):
        r = client.post("/v0/account/teams", json={"name": _name(), "type": t}, headers=get_auth_headers())
        assert r.status_code == 400, r.text

    r = client.post("/v0/account/teams", json={"name": _name()}, headers=get_auth_headers())
    team_id = r.json()["id"]
    r = client.put(f"/v0/account/teams/{team_id}", json={"type": "business"}, headers=get_auth_headers())
    assert r.status_code == 400, r.text
    # An update that leaves the type out keeps it.
    r = client.put(f"/v0/account/teams/{team_id}", json={"name": _name()}, headers=get_auth_headers())
    assert r.status_code == 200, r.text
    assert r.json()["type"] == "enterprise"


@pytest.mark.asyncio
async def test_marketplace_refuses_plan_checkout(test_db, mock_auth, marketplace):
    r = client.post("/v0/account/teams", json={"name": _name()}, headers=get_auth_headers())
    team_id = r.json()["id"]
    r = client.post(
        f"/v0/teams/{team_id}/payments/checkout-session", json={"plan_id": "business"}, headers=get_auth_headers()
    )
    assert r.status_code == 400, r.text
    assert "AWS Marketplace" in r.text


@pytest.mark.asyncio
async def test_ensure_team_types(test_db, monkeypatch):
    ids = [
        (await test_db.teams.insert_one({"name": _name(), "type": t, "members": []})).inserted_id
        for t in ("individual", "business")
    ]
    monkeypatch.delenv("DEPLOYMENT_MODE", raising=False)
    assert await deployment.ensure_team_types(test_db) == 0

    monkeypatch.setenv("DEPLOYMENT_MODE", MARKETPLACE)
    assert await deployment.ensure_team_types(test_db) >= 2
    for i in ids:
        assert (await test_db.teams.find_one({"_id": i}))["type"] == "enterprise"


@pytest.mark.asyncio
async def test_enterprise_team_type_is_unlimited(test_db):
    """A team whose type is enterprise is not blocked by credits, even without a Stripe subscription."""
    now = datetime.now(UTC)
    user_id = (await test_db.users.insert_one(
        {"name": "Billing Test", "email": f"{_name()}@example.com", "created_at": now, "updated_at": now}
    )).inserted_id
    team_id = str(
        (await test_db.teams.insert_one({
            "name": _name(), "type": "individual", "created_at": now, "updated_at": now,
            "members": [{"user_id": user_id, "permission_group_ids": ["admin"]}],
        })).inserted_id
    )
    await sync_payments_customer(db=test_db, team_id=team_id)
    over = CREDIT_CONFIG["granted_credits"] + 1
    with pytest.raises(SPUCreditException):
        await check_payment_limits(team_id, over)

    await test_db.teams.update_one({"_id": ObjectId(team_id)}, {"$set": {"type": "enterprise"}})
    assert await check_payment_limits(team_id, over) is True


@pytest.mark.asyncio
async def test_initial_admin_sign_in_hint(test_db, monkeypatch):
    """The sign-in page hint shows only on the AMI, while the bootstrap admin has its initial password."""
    monkeypatch.setenv("ADMIN_EMAIL", "admin")
    await test_db.users.delete_many({"email": "admin"})
    await test_db.users.insert_one({"email": "admin", "password_change_required": True})

    monkeypatch.delenv("DEPLOYMENT_MODE", raising=False)
    assert client.get("/v0/account/auth/capabilities").json()["initial_admin_sign_in"] is False

    monkeypatch.setenv("DEPLOYMENT_MODE", MARKETPLACE)
    assert client.get("/v0/account/auth/capabilities").json()["initial_admin_sign_in"] is True

    await test_db.users.update_one({"email": "admin"}, {"$set": {"password_change_required": False}})
    assert client.get("/v0/account/auth/capabilities").json()["initial_admin_sign_in"] is False
