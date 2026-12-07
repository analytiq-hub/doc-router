"""Tests for KB search index ensure (post-restore / non-Atlas skip)."""

from unittest.mock import AsyncMock, MagicMock

import pytest

from analytiq_data.kb_search_index_ensure import (
    ensure_all_kb_search_indexes,
    ensure_kb_search_indexes_on_collection,
    is_kb_search_index_command_unsupported,
    list_kb_search_index_names,
)

pytestmark = pytest.mark.ci  # make tests-ci: representative fast sample


def test_is_kb_search_index_command_unsupported():
    assert is_kb_search_index_command_unsupported(Exception("no such command: listSearchIndexes"))
    assert is_kb_search_index_command_unsupported(Exception("Search index management is not supported"))
    assert not is_kb_search_index_command_unsupported(Exception("duplicate key"))


@pytest.mark.asyncio
async def test_list_kb_search_index_names_returns_none_when_unsupported():
    db = MagicMock()
    db.command = AsyncMock(side_effect=Exception("no such command: listSearchIndexes"))
    names = await list_kb_search_index_names(db, "kb_vectors_abc")
    assert names is None


@pytest.mark.asyncio
async def test_ensure_collection_creates_missing_indexes():
    db = MagicMock()
    db.list_collection_names = AsyncMock(return_value=["kb_vectors_abc"])
    db.command = AsyncMock(
        side_effect=[
            {"cursor": {"firstBatch": []}},
            {"ok": 1},
        ]
    )

    outcome = await ensure_kb_search_indexes_on_collection(db, "kb_vectors_abc", 1536)
    assert outcome == "created"
    create_call = db.command.call_args_list[1][0][0]
    assert create_call["createSearchIndexes"] == "kb_vectors_abc"
    created_names = {ix["name"] for ix in create_call["indexes"]}
    assert created_names == {"kb_vector_index", "kb_lexical_index"}


@pytest.mark.asyncio
async def test_ensure_collection_ok_when_indexes_present():
    db = MagicMock()
    db.list_collection_names = AsyncMock(return_value=["kb_vectors_abc"])
    db.command = AsyncMock(
        return_value={
            "cursor": {
                "firstBatch": [
                    {"name": "kb_vector_index"},
                    {"name": "kb_lexical_index"},
                ]
            }
        }
    )

    outcome = await ensure_kb_search_indexes_on_collection(db, "kb_vectors_abc", 1536)
    assert outcome == "ok"
    assert db.command.await_count == 1


@pytest.mark.asyncio
async def test_ensure_collection_skips_unsupported():
    db = MagicMock()
    db.list_collection_names = AsyncMock(return_value=["kb_vectors_abc"])
    db.command = AsyncMock(side_effect=Exception("unknown command createSearchIndexes"))

    outcome = await ensure_kb_search_indexes_on_collection(db, "kb_vectors_abc", 1536)
    assert outcome == "skipped_unsupported"


@pytest.mark.asyncio
async def test_ensure_all_stops_after_unsupported():
    db = MagicMock()
    kb_a = "aaaaaaaaaaaaaaaaaaaaaaaa"
    kb_b = "bbbbbbbbbbbbbbbbbbbbbbbb"
    db.list_collection_names = AsyncMock(
        return_value=[f"kb_vectors_{kb_a}", f"kb_vectors_{kb_b}"]
    )
    db.knowledge_bases.find = MagicMock(
        return_value=AsyncMock(
            to_list=AsyncMock(
                return_value=[
                    {"_id": kb_a, "embedding_dimensions": 1536},
                    {"_id": kb_b, "embedding_dimensions": 1536},
                ]
            )
        )
    )
    db.command = AsyncMock(side_effect=Exception("no such command: listSearchIndexes"))

    summary = await ensure_all_kb_search_indexes(db)
    assert summary["collections_checked"] == 1
    assert summary["skipped_unsupported"] == 1


# --- reconciliation restores lost search indexes ------------------------------------------------

from datetime import UTC, datetime  # noqa: E402
from unittest.mock import patch  # noqa: E402

from bson import ObjectId  # noqa: E402

import analytiq_data as ad  # noqa: E402

RECON_ORG = "6afe2e5ec0d7f78066bd0001"


async def _kb_with_vectors(test_db) -> str:
    kb_id = ObjectId()
    await test_db.knowledge_bases.insert_one({
        "_id": kb_id, "organization_id": RECON_ORG, "name": "KB", "tag_ids": [],
        "embedding_dimensions": 1536, "status": "active", "created_at": datetime.now(UTC),
    })
    await test_db[f"kb_vectors_{kb_id}"].insert_one({"document_id": "d1", "chunk_index": 0})
    return str(kb_id)


@pytest.mark.asyncio
@pytest.mark.parametrize("outcome", ["created", "ok", "skipped_unsupported"])
async def test_reconcile_restores_search_indexes(test_db, outcome):
    kb_id = await _kb_with_vectors(test_db)
    with patch(
        "analytiq_data.kb.reconciliation.ensure_kb_search_indexes_on_collection",
        AsyncMock(return_value=outcome),
    ) as ensure:
        res = await ad.kb.reconciliation.reconcile_knowledge_base(
            ad.common.get_analytiq_client(), RECON_ORG, kb_id=kb_id, dry_run=False
        )
    ensure.assert_awaited_once()
    assert ensure.await_args.args[1:] == (f"kb_vectors_{kb_id}", 1536)
    assert res["search_indexes"] == outcome


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "names,expected",
    [(set(), "missing"), ({"kb_vector_index"}, "missing"), ({"kb_vector_index", "kb_lexical_index"}, "ok"), (None, "skipped_unsupported")],
)
async def test_reconcile_dry_run_only_reports(test_db, names, expected):
    kb_id = await _kb_with_vectors(test_db)
    with patch("analytiq_data.kb.reconciliation.list_kb_search_index_names", AsyncMock(return_value=names)), \
         patch("analytiq_data.kb.reconciliation.ensure_kb_search_indexes_on_collection", AsyncMock()) as ensure:
        res = await ad.kb.reconciliation.reconcile_knowledge_base(
            ad.common.get_analytiq_client(), RECON_ORG, kb_id=kb_id, dry_run=True
        )
    ensure.assert_not_awaited()
    assert res["search_indexes"] == expected


@pytest.mark.asyncio
async def test_reconcile_without_vector_collection(test_db):
    kb_id = ObjectId()
    await test_db.knowledge_bases.insert_one({
        "_id": kb_id, "organization_id": RECON_ORG, "name": "Empty", "tag_ids": [],
        "embedding_dimensions": 1536, "status": "active", "created_at": datetime.now(UTC),
    })
    for dry_run in (True, False):
        res = await ad.kb.reconciliation.reconcile_knowledge_base(
            ad.common.get_analytiq_client(), RECON_ORG, kb_id=str(kb_id), dry_run=dry_run
        )
        assert res["search_indexes"] == "skipped_no_collection"


@pytest.mark.asyncio
async def test_reconcile_index_error_does_not_fail_reconciliation(test_db):
    kb_id = await _kb_with_vectors(test_db)
    with patch(
        "analytiq_data.kb.reconciliation.ensure_kb_search_indexes_on_collection",
        AsyncMock(side_effect=Exception("mongot unreachable")),
    ):
        res = await ad.kb.reconciliation.reconcile_knowledge_base(
            ad.common.get_analytiq_client(), RECON_ORG, kb_id=kb_id, dry_run=False
        )
    assert res["search_indexes"] == "error"
    assert res["missing_documents"] == []
