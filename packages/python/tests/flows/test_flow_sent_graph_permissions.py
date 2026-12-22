"""Running a graph the caller sends is an edit: it takes ``config.write``.

An operator (``runs.execute`` without ``config.write``) runs the saved revision only; listening
on the public test webhook URL, the editor's chat test and seeded or tool-test runs need
``config.write``. Expressions in a preview cannot leave the node views.
"""

from __future__ import annotations

import pytest
from bson import ObjectId

from analytiq_data.team_permissions import BUILTIN_BUILDER, BUILTIN_OPERATOR, BUILTIN_VIEWER
from tests.conftest_utils import client, get_token_headers

MANUAL = {
    "id": "t1",
    "name": "Start",
    "type": "flows.trigger.manual",
    "position": [0, 0],
    "parameters": {},
    "webhook_id": None,
    "disabled": False,
    "on_error": "stop",
    "retry_on_fail": False,
    "max_tries": 1,
    "wait_between_tries_ms": 1000,
    "notes": None,
}
LEAF = "5d7e0c1a-3b2f-4e6d-8a9c-1f2e3d4c5b6a"
HOOK = {
    **MANUAL,
    "id": "hook",
    "name": "Webhook",
    "type": "flows.trigger.webhook",
    "position": [0, 200],
    "parameters": {"http_method": "POST", "webhook_leaf": LEAF},
}


async def _set_member_group(test_db, team_id: str, member_id: str, group: str) -> None:
    await test_db.teams.update_one(
        {"_id": ObjectId(team_id), "members.user_id": member_id},
        {"$set": {"members.$.permission_group_ids": [group]}},
    )


@pytest.mark.asyncio
async def test_running_or_listening_on_a_sent_graph_takes_config_write(team_and_users, test_db):
    team_id = team_and_users["team_id"]
    admin = get_token_headers(team_and_users["admin"]["token"])
    member = get_token_headers(team_and_users["member"]["token"])
    member_id = team_and_users["member"]["id"]

    r = client.post(
        f"/v0/teams/{team_id}/flows",
        json={"name": "Saved", "nodes": [MANUAL], "connections": {}, "settings": {}, "pin_data": None},
        headers=admin,
    )
    assert r.status_code == 200, r.text
    base = f"/v0/teams/{team_id}/flows/{r.json()['flow']['flow_id']}"
    unsaved = {"nodes": [MANUAL, HOOK], "connections": {}, "settings": {}, "pin_data": None}
    seed = {"run_data": {"t1": {}}, "target_node_id": "t1"}
    tool = {"target_node_id": "t1", "tool_test_request": {"tool_name": "x", "arguments": {}}}
    listen = {"webhook_leaf": LEAF, "revision_snapshot": unsaved}
    chat = {"chatInput": "hi", "revision_snapshot": unsaved}

    if True:
        # An operator runs the saved revision, but not a graph, node output or tool call of its own.
        await _set_member_group(test_db, team_id, member_id, BUILTIN_OPERATOR)
        assert client.post(f"{base}/run", json={}, headers=member).status_code == 200
        for body in ({"revision_snapshot": unsaved}, seed, tool):
            r = client.post(f"{base}/run", json=body, headers=member)
            assert r.status_code == 403, (body, r.text)
            assert "config.write" in r.json()["detail"]

        # The public test URL runs whatever graph is listened on; the chat test runs the sent graph.
        for group in (BUILTIN_VIEWER, BUILTIN_OPERATOR):
            await _set_member_group(test_db, team_id, member_id, group)
            assert client.post(f"{base}/webhook-test/listen", json=listen, headers=member).status_code == 403
            assert client.post(f"{base}/chat/test", json=chat, headers=member).status_code == 403
        assert client.post(f"/webhook-test/{LEAF}", json={}).status_code == 404

        await _set_member_group(test_db, team_id, member_id, BUILTIN_BUILDER)
        r = client.post(f"{base}/run", json={"revision_snapshot": unsaved}, headers=member)
        assert r.status_code == 200, r.text
        # The listened graph is validated as a save would be.
        bad = {"webhook_leaf": LEAF, "revision_snapshot": {"nodes": [MANUAL, MANUAL], "connections": {}}}
        assert client.post(f"{base}/webhook-test/listen", json=bad, headers=member).status_code in (400, 422)
        r = client.post(f"{base}/webhook-test/listen", json=listen, headers=member)
        assert r.status_code == 200, r.text


@pytest.mark.asyncio
async def test_expression_preview_refuses_attributes_outside_the_node_views(team_and_users, test_db):
    team_id = team_and_users["team_id"]
    member = get_token_headers(team_and_users["member"]["token"])
    await _set_member_group(test_db, team_id, team_and_users["member"]["id"], BUILTIN_VIEWER)
    r = client.post(
        f"/v0/teams/{team_id}/flows/preview-expression",
        json={
            "expression": "=_node['A'].__init__.__globals__['ad']",
            "nodes": [{"id": "a", "name": "A"}],
            "run_data": {"a": {"data": {"main": [[]]}}},
        },
        headers=member,
    )
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["ok"] is False and body.get("value") is None
    assert "not allowed" in body["error"]
