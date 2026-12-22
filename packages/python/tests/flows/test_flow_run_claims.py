"""Flow run fixes ported from doc-router-delta (2026-12-13).

- A run's writes are fenced by its ``claim_token``: once recovery ends the run or hands it to
  another attempt, the old attempt stops and records nothing.
- Deleting a run whose resume is kept hands its files to the resume.
- A sub-flow run keeps its files under its parent run.
- At most ``WEBHOOK_SYNC_MAX_CONCURRENT`` synchronous webhook replies run at once.
"""

from __future__ import annotations

import pytest
from bson import ObjectId

import analytiq_data as ad
import analytiq_data.queue.queue as queue_mod
import app.routes.flows as flows_routes
from analytiq_data.msg_handlers import process_flow_run_msg
from tests.conftest_utils import TEST_TEAM_ID, client, get_auth_headers

TRIGGER = "t1"
RECOVER = "r1"


def _node(id_: str, name: str, ntype: str, x: int, parameters: dict | None = None) -> dict:
    return {
        "id": id_,
        "name": name,
        "type": ntype,
        "position": [x, 0],
        "parameters": parameters or {},
        "webhook_id": None,
        "disabled": False,
        "on_error": "stop",
        "retry_on_fail": False,
        "max_tries": 1,
        "wait_between_tries_ms": 1000,
        "notes": None,
    }


class _RecoveredMidRunNode:
    """Does what recovery does to a stale run while the old attempt is still going."""

    key = "tests.recovered_mid_run"
    label = "Recovered mid-run"
    description = "Test node: recovery takes the run while it runs."
    category = "Test"
    is_trigger = False
    is_merge = False
    min_inputs = 1
    max_inputs = 1
    outputs = 1
    output_labels = ["main"]
    icon_key = None
    parameter_schema = {"type": "object", "properties": {}, "additionalProperties": False}
    #: "interrupted": recovery ended the run; "reclaimed": put back and claimed by another attempt.
    action = "interrupted"

    def validate_parameters(self, params):
        return []

    async def execute(self, context, node, inputs):
        db = ad.common.get_async_db(context.analytiq_client)
        oid = ObjectId(context.execution_id)
        if self.action == "interrupted":
            await db.flow_executions.update_one(
                {"_id": oid}, {"$set": {"status": "interrupted", "error": {"message": "recovered"}}}
            )
        else:
            await db.flow_executions.update_one(
                {"_id": oid}, {"$set": {"status": "running", "claim_token": "another-attempt"}}
            )
        return [inputs[0] if inputs else []]


@pytest.fixture(autouse=True)
def _stop_background_flow_run_worker():
    _orig = queue_mod.recv_msg

    async def _recv_shim(aclient, qname: str):
        if qname == "flow_run":
            return None
        return await _orig(aclient, qname)

    queue_mod.recv_msg = _recv_shim
    yield
    queue_mod.recv_msg = _orig


@pytest.fixture
def recovered_node():
    ad.flows.register_builtin_nodes()
    node = _RecoveredMidRunNode()
    ad.flows.register(node)
    return node


async def _run_flow_through_worker(name: str) -> str:
    r0 = client.post(f"/v0/teams/{TEST_TEAM_ID}/flows", json={"name": name}, headers=get_auth_headers())
    assert r0.status_code == 200, r0.text
    flow_id = r0.json()["flow"]["flow_id"]
    nodes = [
        _node(TRIGGER, "Start", "flows.trigger.manual", 0),
        _node(RECOVER, "Recover", "tests.recovered_mid_run", 200),
    ]
    connections = {
        TRIGGER: {"main": [[{"dest_node_id": RECOVER, "connection_type": "main", "index": 0}]]},
    }
    r1 = client.put(
        f"/v0/teams/{TEST_TEAM_ID}/flows/{flow_id}",
        json={
            "base_flow_revid": "",
            "name": name,
            "nodes": nodes,
            "connections": connections,
            "settings": {},
            "pin_data": None,
        },
        headers=get_auth_headers(),
    )
    assert r1.status_code == 200, r1.text
    r2 = client.post(f"/v0/teams/{TEST_TEAM_ID}/flows/{flow_id}/run", json={}, headers=get_auth_headers())
    assert r2.status_code == 200, r2.text
    exec_id = r2.json()["execution_id"]

    db = ad.common.get_async_db()
    msg = await db["queues.flow_run"].find_one({"msg.execution_id": exec_id})
    assert msg is not None
    await process_flow_run_msg(ad.common.get_analytiq_client(), msg)
    assert await db["queues.flow_run"].find_one({"_id": msg["_id"]}) is None
    return exec_id


@pytest.mark.asyncio
async def test_a_run_recovered_while_running_keeps_the_recovered_state(test_db, mock_auth, recovered_node):
    recovered_node.action = "interrupted"
    exec_id = await _run_flow_through_worker("Recovered mid-run")
    doc = await ad.common.get_async_db().flow_executions.find_one({"_id": ObjectId(exec_id)})
    # The old attempt's progress and final writes miss: recovery's state stands.
    assert doc["status"] == "interrupted"
    assert doc["error"] == {"message": "recovered"}
    assert RECOVER not in (doc.get("run_data") or {})


@pytest.mark.asyncio
async def test_a_run_claimed_again_is_left_to_the_newer_attempt(test_db, mock_auth, recovered_node):
    recovered_node.action = "reclaimed"
    exec_id = await _run_flow_through_worker("Claimed again")
    doc = await ad.common.get_async_db().flow_executions.find_one({"_id": ObjectId(exec_id)})
    assert doc["status"] == "running"
    assert doc["claim_token"] == "another-attempt"
    assert doc.get("finished_at") is None


@pytest.mark.asyncio
async def test_persist_with_a_stale_token_writes_nothing_and_stops_the_run(test_db):
    aclient = ad.common.get_analytiq_client()
    db = ad.common.get_async_db(aclient)
    oid = ObjectId()
    await db.flow_executions.insert_one(
        {"_id": oid, "team_id": TEST_TEAM_ID, "status": "running", "claim_token": "new", "run_data": {}}
    )
    ctx = ad.flows.ExecutionContext(
        team_id=TEST_TEAM_ID,
        execution_id=str(oid),
        flow_id="f",
        flow_revid="r",
        mode="manual",
        trigger_data={},
        run_data={},
        analytiq_client=aclient,
        claim_token="old",
    )
    await ad.flows.persist_run_data(ctx, {"n1": {"status": "success"}}, last_node_executed="n1")
    assert ctx.claim_lost is True and ctx.stop_requested is True
    doc = await db.flow_executions.find_one({"_id": oid})
    assert doc["run_data"] == {} and "last_node_executed" not in doc

    ctx.claim_token, ctx.claim_lost, ctx.stop_requested = "new", False, False
    await ad.flows.persist_run_data(ctx, {"n1": {"status": "success"}}, last_node_executed="n1")
    assert ctx.claim_lost is False
    assert (await db.flow_executions.find_one({"_id": oid}))["last_node_executed"] == "n1"


async def _blob(aclient, key: str) -> None:
    await ad.mongodb.blob.save_blob_async(
        aclient, bucket="flow_blobs", key=key, blob=b"x", metadata={"mime_type": "text/plain"}
    )


async def _has_blob(aclient, key: str) -> bool:
    return await ad.mongodb.blob.get_blob_async(aclient, bucket="flow_blobs", key=key) is not None


@pytest.mark.asyncio
async def test_deleting_a_run_hands_its_files_to_its_resume(test_db):
    aclient = ad.common.get_analytiq_client()
    db = ad.common.get_async_db(aclient)
    a, b, c = ObjectId(), ObjectId(), ObjectId()
    # a was resumed by b, b by c; each resume's run_data refers to its sources' files.
    await db.flow_executions.insert_many(
        [
            {"_id": a, "team_id": TEST_TEAM_ID, "status": "error", "resumed_by": str(b)},
            {"_id": b, "team_id": TEST_TEAM_ID, "status": "error", "resumed_by": str(c), "resumed_from": str(a)},
            {"_id": c, "team_id": TEST_TEAM_ID, "status": "success", "resumed_from": str(b)},
        ]
    )
    for x in (a, b, c):
        await _blob(aclient, f"{x}/n1/0/data")

    # Deleting a and b together (as retention would) leaves their files to c.
    assert await ad.flows.delete_flow_executions(aclient, db, {"_id": {"$in": [a, b]}}) == 2
    assert await db.flow_executions.count_documents({"_id": {"$in": [a, b]}}) == 0
    heir = await db.flow_executions.find_one({"_id": c})
    assert sorted(heir["inherited_file_runs"]) == sorted([str(a), str(b)])
    for x in (a, b, c):
        assert await _has_blob(aclient, f"{x}/n1/0/data")

    # Deleting c deletes its own files and the ones it inherited.
    assert await ad.flows.delete_flow_executions(aclient, db, {"_id": c}) == 1
    for x in (a, b, c):
        assert not await _has_blob(aclient, f"{x}/n1/0/data")


@pytest.mark.asyncio
async def test_deleting_a_source_first_repoints_older_sources_to_the_live_resume(test_db):
    aclient = ad.common.get_analytiq_client()
    db = ad.common.get_async_db(aclient)
    a, b, c = ObjectId(), ObjectId(), ObjectId()
    await db.flow_executions.insert_many(
        [
            {"_id": a, "team_id": TEST_TEAM_ID, "status": "error", "resumed_by": str(b)},
            {"_id": b, "team_id": TEST_TEAM_ID, "status": "error", "resumed_by": str(c)},
            {"_id": c, "team_id": TEST_TEAM_ID, "status": "success"},
        ]
    )
    await _blob(aclient, f"{a}/n1/0/data")
    await ad.flows.delete_flow_executions(aclient, db, {"_id": b})
    assert (await db.flow_executions.find_one({"_id": a}))["resumed_by"] == str(c)
    await ad.flows.delete_flow_executions(aclient, db, {"_id": a})
    assert await _has_blob(aclient, f"{a}/n1/0/data")
    assert str(a) in (await db.flow_executions.find_one({"_id": c}))["inherited_file_runs"]


@pytest.mark.asyncio
async def test_deleting_a_run_without_a_live_resume_deletes_its_files(test_db):
    aclient = ad.common.get_analytiq_client()
    db = ad.common.get_async_db(aclient)
    a = ObjectId()
    await db.flow_executions.insert_one(
        {"_id": a, "team_id": TEST_TEAM_ID, "status": "error", "resumed_by": str(ObjectId())}
    )
    await _blob(aclient, f"{a}/n1/0/data")
    await _blob(aclient, f"{a}/sub/{ObjectId()}/n1/0/data")
    assert await ad.flows.delete_flow_executions(aclient, db, {"_id": a}) == 1
    assert not await _has_blob(aclient, f"{a}/n1/0/data")
    assert await db.flow_blobs.files.count_documents({"filename": {"$regex": f"^{a}/"}}) == 0


def test_a_sub_flow_run_keeps_its_files_under_its_parent_run() -> None:
    parent = ad.flows.ExecutionContext(
        team_id="t", execution_id="p", flow_id="f", flow_revid="r", mode="manual",
        trigger_data={}, run_data={}, analytiq_client=None,
    )
    assert parent.file_owner_id == "p"
    sub = ad.flows.ExecutionContext(
        team_id="t", execution_id="s", flow_id="g", flow_revid="r", mode="sub_flow",
        trigger_data={}, run_data={}, analytiq_client=None,
        files_execution_id=f"{parent.file_owner_id}/sub/s",
    )
    assert sub.file_owner_id == "p/sub/s"


@pytest.mark.asyncio
async def test_synchronous_webhook_replies_are_capped(test_db, mock_auth, monkeypatch):
    ad.flows.register_builtin_nodes()
    leaf = "0b9f6f8e-2c4d-4b1a-9e7f-3a5c6d7e8f90"
    hook = _node(
        "hook", "Webhook", "flows.trigger.webhook", 0,
        {"http_method": "POST", "webhook_leaf": leaf, "response_mode": "last_node"},
    )
    graph = {"nodes": [hook], "connections": {}, "settings": {}, "pin_data": None}
    r = client.post(f"/v0/teams/{TEST_TEAM_ID}/flows", json={"name": "Sync hook", **graph}, headers=get_auth_headers())
    assert r.status_code == 200, r.text
    flow_id = r.json()["flow"]["flow_id"]
    r = client.post(
        f"/v0/teams/{TEST_TEAM_ID}/flows/{flow_id}/webhook-test/listen",
        json={"webhook_leaf": leaf, "revision_snapshot": graph},
        headers=get_auth_headers(),
    )
    assert r.status_code == 200, r.text

    db = ad.common.get_async_db()
    monkeypatch.setattr(flows_routes, "_webhook_sync_running", flows_routes.WEBHOOK_SYNC_MAX_CONCURRENT)
    r = client.post(f"/webhook-test/{leaf}", json={"a": 1})
    assert r.status_code == 429, r.text
    assert r.headers.get("retry-after") == "5"
    # Refused before anything is stored.
    assert await db.flow_executions.count_documents({"flow_id": flow_id}) == 0

    monkeypatch.setattr(flows_routes, "_webhook_sync_running", 0)
    r = client.post(f"/webhook-test/{leaf}", json={"a": 1})
    assert r.status_code == 200, r.text
    assert flows_routes._webhook_sync_running == 0
    assert await db.flow_executions.count_documents({"flow_id": flow_id}) == 1


@pytest.mark.asyncio
async def test_expired_test_webhook_listeners_are_cleaned_up(test_db):
    from datetime import UTC, datetime, timedelta

    db = ad.common.get_async_db()
    past, future = datetime.now(UTC) - timedelta(minutes=1), datetime.now(UTC) + timedelta(hours=1)
    await db.flow_webhook_routes.insert_many(
        [
            {"_id": "test-only-expired", "test": {"flow_id": "f", "expires_at": past}},
            {"_id": "both", "production": {"flow_id": "f"}, "test": {"flow_id": "f", "expires_at": past}},
            {"_id": "live", "test": {"flow_id": "f", "expires_at": future}},
        ]
    )
    assert await ad.flows.cleanup_flow_scratch(db) == 2
    assert await db.flow_webhook_routes.find_one({"_id": "test-only-expired"}) is None
    both = await db.flow_webhook_routes.find_one({"_id": "both"})
    assert "test" not in both and both["production"] == {"flow_id": "f"}
    assert (await db.flow_webhook_routes.find_one({"_id": "live"}))["test"]["expires_at"]
