"""Knowledge Base Tool dispatch tests (mocked search)."""

from __future__ import annotations

import json
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

import analytiq_data as ad
from analytiq_data.flows.agent_loop.dispatch import execute_tool_call
from analytiq_data.flows.agent_loop.types import NormalizedToolCall
from analytiq_data.flows.tool_wiring import WiredTool, default_kb_tool_name


def _wired_kb(*, kb_id: str = "kb1", tool_name: str = "search_docs") -> WiredTool:
    return WiredTool(
        name=tool_name,
        description="Search docs",
        parameters_schema={"type": "object", "properties": {"query": {"type": "string"}}, "required": ["query"]},
        node_id="kb-node",
        node_type="flows.kb_tool",
        node={
            "id": "kb-node",
            "parameters": {
                "knowledge_base_id": kb_id,
                "tool_name": tool_name,
                "tool_description": "Search docs",
                "default_top_k": 3,
            },
        },
    )


@pytest.fixture
def ctx() -> ad.flows.ExecutionContext:
    return ad.flows.ExecutionContext(
        team_id="team1",
        execution_id="exec1",
        flow_id="flow1",
        flow_revid="rev1",
        mode="manual",
        trigger_data={},
        run_data={},
        analytiq_client=MagicMock(),
    )


def test_default_kb_tool_name_deduplicates() -> None:
    used: set[str] = set()
    first = default_kb_tool_name("Product Docs", used=used)
    used.add(first)
    second = default_kb_tool_name("Product Docs", used=used)
    assert first == "search_product_docs"
    assert second == "search_product_docs_2"


def _hit(**over):
    base = dict(
        document_id="d1", chunk_index=0, content="Claims are paid in 30 days.", document_name="policy.pdf",
        case_id=None, page_start=2, page_end=2, heading_path="Payments", chunk_type="prose", is_matched=True, relevance=0.9,
    )
    return ad.kb.service.Hit(**{**base, **over})


@pytest.mark.asyncio
async def test_kb_dispatch_returns_formatted_results(ctx: ad.flows.ExecutionContext) -> None:
    """The node searches the knowledge base's scope and gives the model numbered passages."""
    wired = _wired_kb()
    call = NormalizedToolCall(id="c1", name="search_docs", arguments={"query": "payment terms"})
    search = AsyncMock(return_value=[_hit()])
    with patch("analytiq_data.flows.agent_loop.dispatch.ad.kb.service.search_knowledge_base", search):
        raw = await execute_tool_call(
            call, wired, ctx, consumer_node_id="agent-1",
            parent_item=ad.flows.FlowItem(json={}, binary={}, meta={}), upstream_nodes_snapshot={},
        )
    assert raw.startswith("[1] policy.pdf, page 2, Payments")
    assert "Claims are paid in 30 days." in raw
    args = search.await_args
    assert args.args[1:4] == ("team1", "kb1", "payment terms") and args.kwargs["top_k"] == 3


@pytest.mark.asyncio
async def test_kb_dispatch_missing_query(ctx: ad.flows.ExecutionContext) -> None:
    wired = _wired_kb()
    tc = NormalizedToolCall(id="1", name="search_docs", arguments={})

    raw = await execute_tool_call(
        tc,
        wired,
        ctx,
        consumer_node_id="agent-1",
        parent_item=ad.flows.FlowItem(json={}, binary={}, meta={}),
        upstream_nodes_snapshot={},
    )

    assert json.loads(raw) == {"error": "query is required"}


@pytest.mark.asyncio
async def test_kb_dispatch_unknown_kb(ctx: ad.flows.ExecutionContext) -> None:
    wired = _wired_kb()
    call = NormalizedToolCall(id="c1", name="search_docs", arguments={"query": "x"})
    with patch(
        "analytiq_data.flows.agent_loop.dispatch.ad.kb.service.search_knowledge_base",
        AsyncMock(side_effect=ValueError("Knowledge base not found")),
    ):
        raw = await execute_tool_call(
            call, wired, ctx, consumer_node_id="agent-1",
            parent_item=ad.flows.FlowItem(json={}, binary={}, meta={}), upstream_nodes_snapshot={},
        )
    assert json.loads(raw) == {"error": "Knowledge base not found"}


@pytest.mark.asyncio
async def test_kb_dispatch_empty_results(ctx: ad.flows.ExecutionContext) -> None:
    wired = _wired_kb()
    call = NormalizedToolCall(id="c1", name="search_docs", arguments={"query": "x"})
    with patch("analytiq_data.flows.agent_loop.dispatch.ad.kb.service.search_knowledge_base", AsyncMock(return_value=[])):
        raw = await execute_tool_call(
            call, wired, ctx, consumer_node_id="agent-1",
            parent_item=ad.flows.FlowItem(json={}, binary={}, meta={}), upstream_nodes_snapshot={},
        )
    assert raw.startswith("No passages were found.")


@pytest.mark.asyncio
async def test_kb_dispatch_not_configured(ctx: ad.flows.ExecutionContext) -> None:
    wired = _wired_kb(kb_id="")
    tc = NormalizedToolCall(id="1", name="search_docs", arguments={"query": "x"})

    raw = await execute_tool_call(
        tc,
        wired,
        ctx,
        consumer_node_id="agent-1",
        parent_item=ad.flows.FlowItem(json={}, binary={}, meta={}),
        upstream_nodes_snapshot={},
    )

    assert json.loads(raw) == {"error": "Knowledge base not configured"}
