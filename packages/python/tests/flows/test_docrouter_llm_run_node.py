"""Tests for ``docrouter.llm_run`` flow node."""

from __future__ import annotations

import asyncio
from typing import Any
from unittest.mock import AsyncMock, patch

import pytest

import analytiq_data as ad
from analytiq_data.docrouter_flows.nodes.llm_node import DocRouterLlmRunNode


def _ctx(*, analytiq_client: object | None = None) -> ad.flows.ExecutionContext:
    return ad.flows.ExecutionContext(
        organization_id="org1",
        execution_id="exec1",
        flow_id="flow1",
        flow_revid="rev1",
        mode="manual",
        trigger_data={},
        run_data={},
        analytiq_client=analytiq_client,
        stop_requested=False,
        logger=None,
    )


def test_node_enables_batch_execute_inputs() -> None:
    node = DocRouterLlmRunNode()
    assert node.batch_execute_inputs is True
    assert node.supports_batch_size is True


def test_validate_parameters_requires_prompt_id() -> None:
    node = DocRouterLlmRunNode()
    assert node.validate_parameters({}) == ["parameters.prompt_id is required"]
    assert node.validate_parameters({"prompt_id": ""}) == ["parameters.prompt_id is required"]
    assert node.validate_parameters({"prompt_id": "p1"}) == []


@pytest.mark.asyncio
async def test_execute_without_ocr_port() -> None:
    main_item = ad.flows.FlowItem(
        json={"document_id": "doc1", "foo": "bar"},
        binary={"pdf": ad.flows.BinaryRef(mime_type="application/pdf", data=b"%PDF")},
        meta={"item_index": 0},
        paired_item=None,
    )
    llm_result = {"field": "value"}

    with patch(
        "analytiq_data.docrouter_flows.nodes.llm_node.flow_services.run_flow_llm_run",
        new=AsyncMock(return_value=llm_result),
    ) as mock_run:
        node = DocRouterLlmRunNode()
        out = await node.execute(
            _ctx(),
            {"id": "llm1", "parameters": {"prompt_id": "prompt1"}},
            [[main_item], []],
        )

    mock_run.assert_awaited_once_with(
        None,
        "org1",
        prompt_id="prompt1",
        item_json={"document_id": "doc1", "foo": "bar"},
        ocr_pages=None,
    )
    assert len(out[0]) == 1
    item = out[0][0]
    assert item.json == {"prompt_id": "prompt1", "llm_result": llm_result}
    assert item.binary["pdf"].mime_type == "application/pdf"


@pytest.mark.asyncio
async def test_execute_pairs_ocr_pages_by_index() -> None:
    main_item = ad.flows.FlowItem(json={"x": 1}, binary={}, meta={}, paired_item=None)
    ocr_item = ad.flows.FlowItem(
        json={"ocr_pages": ["page one", "page two"]},
        binary={},
        meta={},
        paired_item=None,
    )

    with patch(
        "analytiq_data.docrouter_flows.nodes.llm_node.flow_services.run_flow_llm_run",
        new=AsyncMock(return_value={"ok": True}),
    ) as mock_run:
        node = DocRouterLlmRunNode()
        await node.execute(
            _ctx(),
            {"id": "llm1", "parameters": {"prompt_id": "prompt1"}},
            [[main_item], [ocr_item]],
        )

    assert mock_run.await_args.kwargs["ocr_pages"] == ["page one", "page two"]


@pytest.mark.asyncio
async def test_execute_pairs_ocr_by_meta_item_index_when_lane_is_compacted() -> None:
    main_items = [
        ad.flows.FlowItem(json={"i": 0}, binary={}, meta={"item_index": 0}, paired_item=0),
        ad.flows.FlowItem(json={"i": 1}, binary={}, meta={"item_index": 1}, paired_item=1),
        ad.flows.FlowItem(json={"i": 2}, binary={}, meta={"item_index": 2}, paired_item=2),
    ]
    ocr_items = [
        ad.flows.FlowItem(
            json={"ocr_pages": ["pages-0"]},
            binary={},
            meta={"item_index": 0},
            paired_item=0,
        ),
        ad.flows.FlowItem(
            json={"ocr_pages": ["pages-2"]},
            binary={},
            meta={"item_index": 2},
            paired_item=2,
        ),
    ]
    seen: dict[int, list[str] | None] = {}

    async def _record(_client, _org, *, prompt_id, item_json, ocr_pages):
        seen[int(item_json["i"])] = ocr_pages
        return {"ok": True}

    with patch(
        "analytiq_data.docrouter_flows.nodes.llm_node.flow_services.run_flow_llm_run",
        new=AsyncMock(side_effect=_record),
    ):
        node = DocRouterLlmRunNode()
        await node.execute(
            _ctx(),
            {"id": "llm1", "parameters": {"prompt_id": "prompt1"}},
            [main_items, ocr_items],
        )

    assert seen[0] == ["pages-0"]
    assert seen[1] is None
    assert seen[2] == ["pages-2"]


@pytest.mark.asyncio
async def test_execute_output_item_index_matches_batch_position_for_resume() -> None:
    main_items = [
        ad.flows.FlowItem(json={"i": 0}, binary={}, meta={"item_index": 99}, paired_item=None),
        ad.flows.FlowItem(json={"i": 1}, binary={}, meta={"item_index": 99}, paired_item=None),
    ]

    with patch(
        "analytiq_data.docrouter_flows.nodes.llm_node.flow_services.run_flow_llm_run",
        new=AsyncMock(return_value={"ok": True}),
    ):
        node = DocRouterLlmRunNode()
        out = await node.execute(
            _ctx(),
            {"id": "llm1", "parameters": {"prompt_id": "prompt1"}},
            [main_items, []],
        )

    assert out[0][0].meta["item_index"] == 0
    assert out[0][1].meta["item_index"] == 1


@pytest.mark.asyncio
async def test_execute_resume_does_not_substitute_stale_results_by_upstream_meta() -> None:
    main_items = [
        ad.flows.FlowItem(json={"i": 0}, binary={}, meta={"item_index": 99}, paired_item=None),
        ad.flows.FlowItem(json={"i": 1}, binary={}, meta={"item_index": 99}, paired_item=None),
    ]
    cached_0 = ad.flows.FlowItem(
        json={"prompt_id": "prompt1", "llm_result": {"cached": 0}},
        binary={},
        meta={"item_index": 0},
        paired_item=None,
    )
    ctx = _ctx()
    ctx.run_data = {
        "llm1": {
            "status": "partial",
            "items_total": 2,
            "items_completed": 1,
            "data": {"main": [[cached_0]]},
        }
    }

    with patch(
        "analytiq_data.docrouter_flows.nodes.llm_node.flow_services.run_flow_llm_run",
        new=AsyncMock(return_value={"fresh": 1}),
    ) as mock_run:
        node = DocRouterLlmRunNode()
        out = await node.execute(
            ctx,
            {"id": "llm1", "parameters": {"prompt_id": "prompt1"}},
            [main_items, []],
        )

    mock_run.assert_awaited_once()
    assert mock_run.await_args.kwargs["item_json"]["i"] == 1
    assert out[0][0].json["llm_result"] == {"cached": 0}
    assert out[0][1].json["llm_result"] == {"fresh": 1}


@pytest.mark.asyncio
async def test_run_flow_llm_run_builds_messages_and_records_spu(monkeypatch) -> None:
    from analytiq_data.docrouter_flows import services as flow_services

    class _FakeUsage:
        prompt_tokens = 10
        completion_tokens = 5

    class _FakeMessage:
        content = '{"answer": "yes"}'

    class _FakeChoice:
        message = _FakeMessage()

    class _FakeResponse:
        usage = _FakeUsage()
        choices = [_FakeChoice()]

    mock_client = object()
    prompt_revid = "665544332211aabbccddeeff"

    async def fake_resolve(_client, prompt_id: str) -> dict[str, Any]:
        assert prompt_id == "logical-prompt"
        return {"_id": prompt_revid, "prompt_id": prompt_id}

    async def fake_prompt_content(_client, revid: str) -> str:
        assert revid == prompt_revid
        return "Extract the answer."

    async def fake_get_model(_client, revid: str, _org_id=None) -> str:
        return "gpt-4o-mini"

    async def fake_get_key(_client, provider: str) -> str:
        return "test-key"

    async def fake_check_spu(_org_id: str, _spus: int) -> None:
        return None

    async def fake_record_spu(*_args, **_kwargs) -> None:
        return None

    monkeypatch.setattr(flow_services, "_resolve_latest_prompt_revision", fake_resolve)
    monkeypatch.setattr(ad.common, "get_prompt_content", fake_prompt_content)
    monkeypatch.setattr(ad.llm, "get_llm_model", fake_get_model)
    monkeypatch.setattr(ad.llm, "get_llm_key", fake_get_key)
    monkeypatch.setattr(ad.payments, "check_spu_limits", fake_check_spu)
    monkeypatch.setattr(ad.payments, "record_spu_usage", fake_record_spu)
    monkeypatch.setattr(ad.payments, "compute_spu_to_charge", lambda cost, min_spu: min_spu)
    monkeypatch.setattr(
        "analytiq_data.docrouter_flows.services.litellm.supports_response_schema",
        lambda **kwargs: False,
    )
    monkeypatch.setattr(
        "analytiq_data.docrouter_flows.services.litellm.completion_cost",
        lambda **kwargs: 0.0,
    )

    with patch(
        "analytiq_data.docrouter_flows.services.ad.llm.agent_completion",
        new=AsyncMock(return_value=_FakeResponse()),
    ) as mock_llm:
        result = await flow_services.run_flow_llm_run(
            mock_client,
            "org1",
            prompt_id="logical-prompt",
            item_json={"foo": "bar"},
            ocr_pages=["line 1", "line 2"],
        )

    assert result == {"answer": "yes"}
    messages = mock_llm.await_args.kwargs["messages"]
    user_content = messages[1]["content"]
    assert "Extract the answer." in user_content
    assert '"foo": "bar"' in user_content
    assert "ocr_text:" in user_content
    assert "line 1\nline 2" in user_content


@pytest.mark.asyncio
async def test_run_flow_llm_run_retries_once_on_default_model(monkeypatch) -> None:
    """A "model gone" error from the vendor: the flow step retries once on the default model."""
    from analytiq_data.docrouter_flows import services as flow_services

    class _FakeResponse:
        class usage:  # noqa: N801
            prompt_tokens = 1
            completion_tokens = 1

        class _Choice:
            class message:  # noqa: N801
                content = '{"answer": "ok"}'

        choices = [_Choice()]

    async def fake_resolve(_client, prompt_id):
        return {"_id": "665544332211aabbccddeeff", "prompt_id": prompt_id}

    async def fake_async(*_args, **_kwargs):
        return None

    async def fake_text(*_args, **_kwargs):
        return "Extract the answer."

    async def fake_model(*_args, **_kwargs):
        return "gpt-4o-mini"

    async def fake_default(_org_id=None):
        return "gpt-4o"

    monkeypatch.setattr(flow_services, "_resolve_latest_prompt_revision", fake_resolve)
    monkeypatch.setattr(ad.common, "get_prompt_content", fake_text)
    monkeypatch.setattr(ad.llm, "get_llm_model", fake_model)
    monkeypatch.setattr(ad.llm, "default_model", fake_default)
    monkeypatch.setattr(ad.llm, "get_llm_key", fake_text)
    monkeypatch.setattr(ad.payments, "check_spu_limits", fake_async)
    monkeypatch.setattr(ad.payments, "record_spu_usage", fake_async)
    monkeypatch.setattr(ad.payments, "compute_spu_to_charge", lambda cost, min_spu: min_spu)
    monkeypatch.setattr("analytiq_data.docrouter_flows.services.litellm.supports_response_schema", lambda **k: False)
    monkeypatch.setattr("analytiq_data.docrouter_flows.services.litellm.completion_cost", lambda **k: 0.0)

    gone = Exception("litellm.NotFoundError: The model `gpt-4o-mini` does not exist")
    with patch(
        "analytiq_data.docrouter_flows.services.ad.llm.agent_completion",
        new=AsyncMock(side_effect=[gone, _FakeResponse()]),
    ) as mock_llm:
        result = await flow_services.run_flow_llm_run(object(), "org1", prompt_id="p", item_json={})

    assert result == {"answer": "ok"}
    assert [c.kwargs["model"] for c in mock_llm.await_args_list] == ["gpt-4o-mini", "gpt-4o"]


@pytest.mark.asyncio
async def test_execute_runs_items_with_batch_size() -> None:
    active = 0
    max_active = 0
    lock = asyncio.Lock()
    main_items = [
        ad.flows.FlowItem(json={"i": i}, binary={}, meta={}, paired_item=None) for i in range(10)
    ]

    async def _slow_run(*_args, **_kwargs):
        nonlocal active, max_active
        async with lock:
            active += 1
            max_active = max(max_active, active)
        await asyncio.sleep(0.02)
        async with lock:
            active -= 1
        return {"ok": True}

    with patch(
        "analytiq_data.docrouter_flows.nodes.llm_node.flow_services.run_flow_llm_run",
        new=AsyncMock(side_effect=_slow_run),
    ) as mock_run:
        node = DocRouterLlmRunNode()
        out = await node.execute(
            _ctx(),
            {"id": "llm1", "parameters": {"prompt_id": "prompt1"}, "batch_size": 8},
            [main_items, []],
        )

    assert mock_run.await_count == 10
    assert len(out[0]) == 10
    assert max_active <= 8
    assert max_active >= 2


@pytest.mark.asyncio
async def test_execute_default_batch_size_is_sequential() -> None:
    active = 0
    max_active = 0
    lock = asyncio.Lock()
    main_items = [
        ad.flows.FlowItem(json={"i": i}, binary={}, meta={}, paired_item=None) for i in range(4)
    ]

    async def _slow_run(*_args, **_kwargs):
        nonlocal active, max_active
        async with lock:
            active += 1
            max_active = max(max_active, active)
        await asyncio.sleep(0.02)
        async with lock:
            active -= 1
        return {"ok": True}

    with patch(
        "analytiq_data.docrouter_flows.nodes.llm_node.flow_services.run_flow_llm_run",
        new=AsyncMock(side_effect=_slow_run),
    ):
        node = DocRouterLlmRunNode()
        await node.execute(
            _ctx(),
            {"id": "llm1", "parameters": {"prompt_id": "prompt1"}},
            [main_items, []],
        )

    assert max_active == 1


@pytest.mark.asyncio
async def test_execute_respects_node_batch_size_setting() -> None:
    active = 0
    max_active = 0
    lock = asyncio.Lock()
    main_items = [
        ad.flows.FlowItem(json={"i": i}, binary={}, meta={}, paired_item=None) for i in range(6)
    ]

    async def _slow_run(*_args, **_kwargs):
        nonlocal active, max_active
        async with lock:
            active += 1
            max_active = max(max_active, active)
        await asyncio.sleep(0.02)
        async with lock:
            active -= 1
        return {"ok": True}

    with patch(
        "analytiq_data.docrouter_flows.nodes.llm_node.flow_services.run_flow_llm_run",
        new=AsyncMock(side_effect=_slow_run),
    ):
        node = DocRouterLlmRunNode()
        await node.execute(
            _ctx(),
            {"id": "llm1", "parameters": {"prompt_id": "prompt1"}, "batch_size": 2},
            [main_items, []],
        )

    assert max_active <= 2
    assert max_active >= 2
