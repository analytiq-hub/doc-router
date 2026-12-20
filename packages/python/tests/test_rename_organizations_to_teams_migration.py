"""RenameOrganizationsToTeams: the organizations collection, organization_id / org_id fields, the
Team plan and the org.admin capability become teams, team_id, business and team.admin, and back."""

import pytest
import pytest_asyncio
from bson import ObjectId

from analytiq_data.migrations.migration import RenameOrganizationsToTeams

pytestmark = pytest.mark.ci  # uv run tests ci: representative fast sample


async def _seed(db) -> tuple[ObjectId, str]:
    team_oid = ObjectId()
    team_id = str(team_oid)
    other = str(ObjectId())
    await db.organizations.insert_one({
        "_id": team_oid,
        "name": "Acme",
        "type": "team",
        "members": [{"user_id": "u1", "permission_group_ids": ["admin"]}],
        "permission_groups": [
            {"id": "admin", "capabilities": ["documents.read", "org.admin"]},
            {"id": "viewer", "capabilities": ["documents.read"]},
            {"id": "custom"},  # no capabilities list
        ],
    })
    # Same credential name in two organizations: fine under (organization_id, name), and must stay
    # fine while the field is renamed (the unique index is dropped first).
    await db.credentials.create_index([("organization_id", 1), ("name", 1)], unique=True, name="credentials_org_name_unique")
    await db.credentials.insert_many([
        {"organization_id": team_id, "name": "smtp"},
        {"organization_id": other, "name": "smtp"},
    ])
    await db.docs.insert_one({"organization_id": team_id, "user_file_name": "a.pdf"})
    await db.flow_results.insert_one({"org_id": team_id, "document_id": "d1"})
    await db.payments_customers.insert_one({"org_id": team_id, "stripe_customer_id": "cus_1"})
    await db["files.files"].insert_one({"filename": "f", "metadata": {"organization_id": team_id}})
    await db.webhook_deliveries.insert_one({"organization_id": team_id, "payload": {"organization_id": team_id}})
    await db["queues.flow_run"].insert_one({"status": "pending", "msg": {"organization_id": team_id, "flow_id": "f1"}})
    await db.flow_webhook_routes.insert_one({"_id": "leaf", "production": {"organization_id": team_id}, "test": {"organization_id": team_id}})
    await db.stripe_events.insert_one({"data": {"object": {"metadata": {"org_id": team_id}}}, "org_id": team_id})
    return team_oid, team_id


@pytest_asyncio.fixture
async def empty_db(test_db):
    """A database of its own: the shared test database already has a teams collection."""
    client = test_db.client
    name = f"{test_db.name}_rename"
    await client.drop_database(name)
    yield client[name]
    await client.drop_database(name)


@pytest.mark.asyncio
async def test_rename_organizations_to_teams_up_and_down(empty_db):
    db = empty_db
    team_oid, team_id = await _seed(db)
    migration = RenameOrganizationsToTeams()

    assert await migration.up(db) is True

    names = await db.list_collection_names()
    assert "organizations" not in names
    team = await db.teams.find_one({"_id": team_oid})
    assert team["type"] == "business"
    assert team["permission_groups"][0]["capabilities"] == ["documents.read", "team.admin"]
    assert "capabilities" not in team["permission_groups"][2]
    assert await db.credentials.count_documents({"team_id": {"$exists": True}}) == 2
    assert await db.credentials.count_documents({"organization_id": {"$exists": True}}) == 0
    assert "credentials_org_name_unique" not in [i["name"] async for i in db.credentials.list_indexes()]
    assert (await db.docs.find_one({}))["team_id"] == team_id
    assert (await db.flow_results.find_one({}))["team_id"] == team_id
    assert (await db.payments_customers.find_one({}))["team_id"] == team_id
    assert (await db["files.files"].find_one({}))["metadata"] == {"team_id": team_id}
    delivery = await db.webhook_deliveries.find_one({})
    assert delivery["team_id"] == team_id and delivery["payload"] == {"team_id": team_id}
    assert (await db["queues.flow_run"].find_one({}))["msg"] == {"team_id": team_id, "flow_id": "f1"}
    route = await db.flow_webhook_routes.find_one({"_id": "leaf"})
    assert route["production"] == {"team_id": team_id} and route["test"] == {"team_id": team_id}
    event = await db.stripe_events.find_one({})
    assert event["org_id"] == team_id and event["data"]["object"]["metadata"] == {"org_id": team_id}

    assert await migration.up(db) is True  # safe to run again

    assert await migration.down(db) is True

    names = await db.list_collection_names()
    assert "organizations" in names and "teams" not in names
    org = await db.organizations.find_one({"_id": team_oid})
    assert org["type"] == "team"
    assert org["permission_groups"][0]["capabilities"] == ["documents.read", "org.admin"]
    assert await db.credentials.count_documents({"organization_id": {"$exists": True}}) == 2
    assert (await db.flow_results.find_one({}))["org_id"] == team_id
    assert (await db.payments_customers.find_one({}))["org_id"] == team_id
    assert (await db["files.files"].find_one({}))["metadata"] == {"organization_id": team_id}
    assert (await db["queues.flow_run"].find_one({}))["msg"] == {"organization_id": team_id, "flow_id": "f1"}


@pytest.mark.asyncio
async def test_rename_refuses_when_both_collections_have_documents(empty_db):
    await empty_db.organizations.insert_one({"name": "old"})
    await empty_db.teams.insert_one({"name": "new"})
    assert await RenameOrganizationsToTeams().up(empty_db) is False
    assert await empty_db.organizations.count_documents({}) == 1
