import pytest
from bson import ObjectId

from analytiq_data.team_permissions import (
    ALL_CAPABILITIES,
    BUILTIN_ADMIN,
    BUILTIN_BUILDER,
    BUILTIN_OPERATOR,
    BUILTIN_VIEWER,
    CAPABILITY_CONFIG_READ,
    CAPABILITY_CONFIG_WRITE,
    CAPABILITY_DOCUMENTS_READ,
    CAPABILITY_DOCUMENTS_WRITE,
    CAPABILITY_TEAM_ADMIN,
    CAPABILITY_RUNS_EXECUTE,
    build_member_entry,
    effective_capabilities_for_member,
    member_has_capability,
    members_include_team_admin,
)
from analytiq_data.team_permissions import builtin_permission_groups_document

pytestmark = pytest.mark.ci  # uv run tests ci: representative fast sample


def test_viewer_cannot_write_config():
    team = {"permission_groups": builtin_permission_groups_document()}
    member = build_member_entry("u1", permission_group_ids=[BUILTIN_VIEWER])
    assert not member_has_capability(team, member, CAPABILITY_CONFIG_WRITE)
    assert member_has_capability(team, member, "config.read")


def test_builder_has_config_write():
    team = {"permission_groups": builtin_permission_groups_document()}
    member = build_member_entry("u1", permission_group_ids=[BUILTIN_BUILDER])
    assert member_has_capability(team, member, CAPABILITY_CONFIG_WRITE)


def test_admin_team_capability():
    team = {"permission_groups": builtin_permission_groups_document()}
    member = build_member_entry("u1", permission_group_ids=[BUILTIN_ADMIN])
    assert member_has_capability(team, member, CAPABILITY_TEAM_ADMIN)


def test_members_include_team_admin_requires_admin_group():
    team = {"permission_groups": builtin_permission_groups_document()}
    assert members_include_team_admin(
        [{"user_id": "a", "permission_group_ids": [BUILTIN_ADMIN]}], team
    )
    assert not members_include_team_admin(
        [{"user_id": "a", "permission_group_ids": [BUILTIN_OPERATOR]}], team
    )


def test_effective_capabilities_union():
    team = {"permission_groups": builtin_permission_groups_document()}
    member = {
        "user_id": "u1",
        "permission_group_ids": [BUILTIN_VIEWER, BUILTIN_OPERATOR],
    }
    caps = effective_capabilities_for_member(team, member)
    assert CAPABILITY_CONFIG_WRITE not in caps
    assert "runs.execute" in caps


def test_viewer_effective_capabilities_exact():
    team = {"permission_groups": builtin_permission_groups_document()}
    member = build_member_entry("u1", permission_group_ids=[BUILTIN_VIEWER])
    caps = set(effective_capabilities_for_member(team, member))
    assert caps == {CAPABILITY_DOCUMENTS_READ, CAPABILITY_CONFIG_READ}


def test_operator_effective_capabilities_exact():
    team = {"permission_groups": builtin_permission_groups_document()}
    member = build_member_entry("u1", permission_group_ids=[BUILTIN_OPERATOR])
    caps = set(effective_capabilities_for_member(team, member))
    assert caps == {
        CAPABILITY_DOCUMENTS_READ,
        CAPABILITY_CONFIG_READ,
        CAPABILITY_DOCUMENTS_WRITE,
        CAPABILITY_RUNS_EXECUTE,
    }


def test_builder_effective_capabilities_exact():
    team = {"permission_groups": builtin_permission_groups_document()}
    member = build_member_entry("u1", permission_group_ids=[BUILTIN_BUILDER])
    caps = set(effective_capabilities_for_member(team, member))
    assert caps == {
        CAPABILITY_DOCUMENTS_READ,
        CAPABILITY_CONFIG_READ,
        CAPABILITY_DOCUMENTS_WRITE,
        CAPABILITY_RUNS_EXECUTE,
        CAPABILITY_CONFIG_WRITE,
    }


def test_admin_effective_capabilities_all():
    team = {"permission_groups": builtin_permission_groups_document()}
    member = build_member_entry("u1", permission_group_ids=[BUILTIN_ADMIN])
    caps = set(effective_capabilities_for_member(team, member))
    assert caps == set(ALL_CAPABILITIES)


@pytest.mark.asyncio
async def test_operator_permissions_me_no_config_write(team_and_users, test_db):
    from bson import ObjectId
    from tests.conftest_utils import client, get_token_headers

    team_id = team_and_users["team_id"]
    member_id = team_and_users["member"]["id"]
    await test_db.teams.update_one(
        {"_id": ObjectId(team_id), "members.user_id": member_id},
        {"$set": {"members.$.permission_group_ids": [BUILTIN_OPERATOR]}},
    )
    resp = client.get(
        f"/v0/teams/{team_id}/permissions/me",
        headers=get_token_headers(team_and_users["member"]["token"]),
    )
    assert resp.status_code == 200, resp.text
    data = resp.json()
    assert CAPABILITY_CONFIG_WRITE not in data["capabilities"]
    assert data["persona"] == BUILTIN_OPERATOR
    assert CAPABILITY_DOCUMENTS_WRITE in data["capabilities"]
    assert CAPABILITY_RUNS_EXECUTE in data["capabilities"]


@pytest.mark.asyncio
async def test_viewer_permissions_me_no_config_write(team_and_users, test_db):
    from bson import ObjectId
    from tests.conftest_utils import client, get_token_headers

    team_id = team_and_users["team_id"]
    member_id = team_and_users["member"]["id"]
    await test_db.teams.update_one(
        {"_id": ObjectId(team_id), "members.user_id": member_id},
        {"$set": {"members.$.permission_group_ids": [BUILTIN_VIEWER]}},
    )
    resp = client.get(
        f"/v0/teams/{team_id}/permissions/me",
        headers=get_token_headers(team_and_users["member"]["token"]),
    )
    assert resp.status_code == 200, resp.text
    data = resp.json()
    assert CAPABILITY_CONFIG_WRITE not in data["capabilities"]
    assert data["persona"] == BUILTIN_VIEWER
    assert set(data["capabilities"]) == {
        CAPABILITY_DOCUMENTS_READ,
        CAPABILITY_CONFIG_READ,
    }
    assert CAPABILITY_DOCUMENTS_WRITE not in data["capabilities"]


@pytest.mark.asyncio
async def test_admin_permissions_me_all_capabilities(team_and_users, test_db):
    from tests.conftest_utils import client, get_token_headers

    team_id = team_and_users["team_id"]
    member_id = team_and_users["member"]["id"]
    await test_db.teams.update_one(
        {"_id": ObjectId(team_id), "members.user_id": member_id},
        {"$set": {"members.$.permission_group_ids": [BUILTIN_ADMIN]}},
    )
    resp = client.get(
        f"/v0/teams/{team_id}/permissions/me",
        headers=get_token_headers(team_and_users["member"]["token"]),
    )
    assert resp.status_code == 200, resp.text
    data = resp.json()
    assert set(data["capabilities"]) == set(ALL_CAPABILITIES)
    assert data["persona"] == BUILTIN_ADMIN


@pytest.mark.asyncio
async def test_permissions_me_endpoint(team_and_users):
    from tests.conftest_utils import client, get_token_headers

    team_id = team_and_users["team_id"]
    member = team_and_users["member"]
    resp = client.get(
        f"/v0/teams/{team_id}/permissions/me",
        headers=get_token_headers(member["token"]),
    )
    assert resp.status_code == 200, resp.text
    data = resp.json()
    assert CAPABILITY_CONFIG_WRITE in data["capabilities"]
    assert BUILTIN_BUILDER in data["permission_group_ids"]
    assert data["persona"] == BUILTIN_BUILDER


@pytest.mark.asyncio
async def test_team_member_can_get_co_member_user(team_and_users, test_db):
    from bson import ObjectId
    from tests.conftest_utils import client, get_token_headers

    team_id = team_and_users["team_id"]
    admin_id = team_and_users["admin"]["id"]
    member_id = team_and_users["member"]["id"]

    await test_db.teams.update_one(
        {"_id": ObjectId(team_id), "members.user_id": member_id},
        {"$set": {"members.$.permission_group_ids": [BUILTIN_VIEWER]}},
    )

    resp = client.get(
        f"/v0/account/users?user_id={admin_id}",
        headers=get_token_headers(team_and_users["member"]["session_token"]),
    )
    assert resp.status_code == 200, resp.text
    assert resp.json()["users"][0]["id"] == admin_id

    resp = client.get(
        f"/v0/account/users?user_id={admin_id}",
        headers=get_token_headers(team_and_users["outsider"]["session_token"]),
    )
    assert resp.status_code == 403, resp.text


@pytest.mark.asyncio
async def test_sysadmin_permissions_me_without_membership(team_and_users, test_db):
    from tests.conftest_utils import client
    from app.main import app
    from app.auth import get_current_user
    from app.models import User
    from analytiq_data.team_permissions import ALL_CAPABILITIES

    team_id = team_and_users["team_id"]
    sysadmin_id = str(ObjectId())
    await test_db.users.insert_one(
        {
            "_id": ObjectId(sysadmin_id),
            "email": "support-sysadmin2@example.com",
            "name": "Support",
            "system_role": "sysadmin",
            "email_verified": True,
        }
    )

    async def support_user():
        return User(user_id=sysadmin_id, user_name="Support", token_type="jwt")

    app.dependency_overrides[get_current_user] = support_user
    try:
        resp = client.get(f"/v0/teams/{team_id}/permissions/me")
        assert resp.status_code == 200, resp.text
        data = resp.json()
        assert set(data["capabilities"]) == set(ALL_CAPABILITIES)
    finally:
        app.dependency_overrides.pop(get_current_user, None)


@pytest.mark.asyncio
async def test_sysadmin_can_read_subscription_without_team_membership(team_and_users, test_db):
    from tests.conftest_utils import client

    team_id = team_and_users["team_id"]
    sysadmin_id = str(ObjectId())
    await test_db.users.insert_one(
        {
            "_id": ObjectId(sysadmin_id),
            "email": "support-sysadmin@example.com",
            "name": "Support",
            "system_role": "sysadmin",
            "email_verified": True,
        }
    )
    from app.main import app
    from app.auth import get_current_user
    from app.models import User

    async def support_user():
        return User(user_id=sysadmin_id, user_name="Support", token_type="jwt")

    app.dependency_overrides[get_current_user] = support_user
    try:
        resp = client.get(f"/v0/teams/{team_id}/payments/subscription")
        assert resp.status_code == 200, resp.text
    finally:
        app.dependency_overrides.pop(get_current_user, None)


@pytest.mark.asyncio
async def test_viewer_cannot_read_subscription(team_and_users, test_db):
    from tests.conftest_utils import client, get_token_headers

    team_id = team_and_users["team_id"]
    member_id = team_and_users["member"]["id"]
    await test_db.teams.update_one(
        {"_id": ObjectId(team_id), "members.user_id": member_id},
        {"$set": {"members.$.permission_group_ids": [BUILTIN_VIEWER]}},
    )
    resp = client.get(
        f"/v0/teams/{team_id}/payments/subscription",
        headers=get_token_headers(team_and_users["member"]["token"]),
    )
    assert resp.status_code == 403, resp.text


@pytest.mark.asyncio
async def test_viewer_cannot_create_case(team_and_users, test_db):
    from tests.conftest_utils import client, get_token_headers

    team_id = team_and_users["team_id"]
    member_id = team_and_users["member"]["id"]
    await test_db.teams.update_one(
        {"_id": ObjectId(team_id), "members.user_id": member_id},
        {"$set": {"members.$.permission_group_ids": [BUILTIN_VIEWER]}},
    )
    resp = client.post(
        f"/v0/teams/{team_id}/cases",
        json={"name": "VIEWER-CASE-1"},
        headers=get_token_headers(team_and_users["member"]["token"]),
    )
    assert resp.status_code == 403, resp.text


@pytest.mark.asyncio
async def test_operator_can_create_case(team_and_users, test_db):
    from tests.conftest_utils import client, get_token_headers

    team_id = team_and_users["team_id"]
    member_id = team_and_users["member"]["id"]
    await test_db.teams.update_one(
        {"_id": ObjectId(team_id), "members.user_id": member_id},
        {"$set": {"members.$.permission_group_ids": [BUILTIN_OPERATOR]}},
    )
    resp = client.post(
        f"/v0/teams/{team_id}/cases",
        json={"name": "OP-CASE-1"},
        headers=get_token_headers(team_and_users["member"]["token"]),
    )
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body["name"] == "OP-CASE-1"
    import analytiq_data as ad

    assert ad.common.is_valid_object_id(body["case_id"])


@pytest.mark.asyncio
async def test_viewer_cannot_create_tag(team_and_users, test_db):
    from tests.conftest_utils import client, get_token_headers

    team_id = team_and_users["team_id"]
    member_id = team_and_users["member"]["id"]
    await test_db.teams.update_one(
        {"_id": ObjectId(team_id), "members.user_id": member_id},
        {"$set": {"members.$.permission_group_ids": [BUILTIN_VIEWER]}},
    )
    resp = client.post(
        f"/v0/teams/{team_id}/tags",
        json={"name": "viewer-tag", "color": "#000000"},
        headers=get_token_headers(team_and_users["member"]["token"]),
    )
    assert resp.status_code == 403, resp.text
