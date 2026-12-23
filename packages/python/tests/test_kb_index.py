"""A document's index: ``get_chunks``, the ``kb_index`` job and the index routes (delta's
``tests/test_kb_index.py``, on MongoDB: docs/knowledge_base_scope_plan.md).

The embedding model is a fake (``ad.llm.aembedding``) whose vectors come from the text, so identical
texts embed alike, and which records what it was asked. OCR results are stored as Markdown pages
(the shape a Mistral or LLM OCR saves); MongoDB Search indexes are not created (nothing searches)."""

import hashlib
from datetime import UTC, datetime
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from bson import ObjectId

import analytiq_data as ad
from analytiq_data.kb import EMBEDDING_MODELS
from analytiq_data.kb.index import chunk_config_hash, compact_markdown_tables, get_chunks, team_kb_config
from analytiq_data.kb.models import OPENAI_SMALL
from tests.conftest_utils import TEST_TEAM_ID, client, get_auth_headers

pytestmark = pytest.mark.ci

PARA = (
    "The insured reported water damage in the kitchen after a pipe burst on Tuesday. "
    "The adjuster inspected the property and found damage to the floor and cabinets. "
)


def _vector(text: str, width: int) -> list[float]:
    digest = hashlib.sha256(text.encode()).digest()
    return [digest[i % len(digest)] / 255.0 for i in range(width)]


@pytest.fixture
def embedded(monkeypatch):
    """The fake embedding model: the texts it was asked, per call."""
    calls: list[list[str]] = []

    async def fake(analytiq_client, model, texts, **extra):
        calls.append(list(texts))
        width = EMBEDDING_MODELS[model].width
        return SimpleNamespace(
            data=[{"index": i, "embedding": _vector(t, width)} for i, t in enumerate(texts)],
            usage=SimpleNamespace(total_tokens=len(texts)),
        )

    monkeypatch.setattr(ad.llm, "aembedding", fake)
    monkeypatch.setattr(ad.payments, "check_spu_limits", AsyncMock(return_value=True))
    monkeypatch.setattr(ad.payments, "record_spu_usage", AsyncMock(return_value=None))
    monkeypatch.setattr("analytiq_data.kb.index.ensure_team_kb_search_indexes", AsyncMock(return_value="ok"))
    return calls


async def _document(test_db, pages: list[str] | None, *, name: str = "claim.pdf", team_id: str = TEST_TEAM_ID) -> str:
    """A document with these OCR pages (None: no OCR yet)."""
    doc_id = ObjectId()
    await test_db.docs.insert_one(
        {
            "_id": doc_id,
            "team_id": team_id,
            "user_file_name": name,
            "mongo_file_name": f"{doc_id}.pdf",
            "pdf_file_name": f"{doc_id}.pdf",
            "upload_date": datetime.now(UTC),
            "state": "ocr_completed",
            "tag_ids": [],
            "metadata": {},
        }
    )
    if pages is not None:
        await _ocr(str(doc_id), pages)
    return str(doc_id)


async def _ocr(doc_id: str, pages: list[str]) -> None:
    await ad.ocr.save_ocr_json(
        ad.common.get_analytiq_client(),
        doc_id,
        {"pages": [{"index": i, "markdown": p} for i, p in enumerate(pages)]},
        metadata={"ocr_type": "mistral"},
    )


def _client():
    return ad.common.get_analytiq_client()


@pytest.mark.asyncio
async def test_a_document_is_indexed(test_db, embedded):
    doc_id = await _document(test_db, ["# Loss notice\n\n" + PARA * 20, "## Coverage\n\n" + PARA * 20])
    chunks = await get_chunks(_client(), TEST_TEAM_ID, doc_id)
    assert len(chunks) > 2
    assert chunks[0].page_start == 1 and chunks[-1].page_end == 2
    row = await test_db.kb_docs.find_one({"_id": doc_id})
    cfg = await team_kb_config(_client(), TEST_TEAM_ID)
    assert row["status"] == "completed" and row["chunk_count"] == len(chunks)
    assert row["model"] == cfg.embedding_model and row["chunk_config"] == chunk_config_hash(cfg)
    stored = await test_db[f"kb_chunks_{TEST_TEAM_ID}"].find({"document_id": doc_id}).to_list(None)
    assert len(stored) == len(chunks) and all(len(c["embedding"]) == 1024 for c in stored)  # Titan V2
    # The page count comes from the OCR.
    doc = await test_db.docs.find_one({"_id": ObjectId(doc_id)})
    assert (doc["page_count"], doc["pages_counted"]) == (2, True)


def test_markdown_tables_lose_their_padding():
    padded = "\n".join([
        "Intro text  with  spaces stays.",
        "| Name" + " " * 300 + "| Amount   |",
        "|" + "-" * 304 + "|:--------:|",
        "| Water \\| flood" + " " * 290 + "|   1,200  |",
    ])
    assert compact_markdown_tables(padded).split("\n") == [
        "Intro text  with  spaces stays.",
        "| Name | Amount |",
        "| --- | :---: |",
        "| Water \\| flood | 1,200 |",
    ]


@pytest.mark.asyncio
async def test_a_wide_padded_table_makes_whole_table_passages(test_db, embedded):
    """textractor pads a table's cells to the column width: a two-column page read as a table had
    rows of 2,000 characters, cut by characters into passages of spaces with no header."""
    width = 1000
    rows = [f"| {'Clause ' + str(i) + ': ' + PARA[:200]:<{width}} | {'Note ' + str(i):<{width}} |" for i in range(60)]
    table = "\n".join([f"| {'Policy':<{width}} | {'Remarks':<{width}} |", "|" + "-" * (width + 2) + "|" + "-" * (width + 2) + "|", *rows])
    doc_id = await _document(test_db, ["## Schedule\n\n" + table])
    chunks = await get_chunks(_client(), TEST_TEAM_ID, doc_id)
    tables = [c for c in chunks if c.chunk_type == "table"]
    assert len(tables) > 1
    for c in tables:
        lines = c.text.split("\n")
        assert lines[:2] == ["| Policy | Remarks |", "| --- | --- |"]  # every passage is a table with its header
        assert "  " not in c.text and len(lines) > 2
    assert sum(c.text.count("| Clause ") for c in tables) >= 60


@pytest.mark.asyncio
async def test_a_current_index_is_not_made_again(test_db, embedded):
    doc_id = await _document(test_db, [PARA * 10])
    first = await get_chunks(_client(), TEST_TEAM_ID, doc_id)
    calls = len(embedded)
    again = await get_chunks(_client(), TEST_TEAM_ID, doc_id)
    assert len(embedded) == calls and [c.text for c in again] == [c.text for c in first]


@pytest.mark.asyncio
async def test_identical_text_is_embedded_once(test_db, embedded):
    one = await _document(test_db, [PARA * 10])
    two = await _document(test_db, [PARA * 10])
    await get_chunks(_client(), TEST_TEAM_ID, one)
    calls = len(embedded)
    await get_chunks(_client(), TEST_TEAM_ID, two)
    assert len(embedded) == calls  # every passage of the second lent its embedding from the first
    assert (await test_db.kb_docs.find_one({"_id": two}))["chunk_count"] > 0


@pytest.mark.asyncio
async def test_a_new_ocr_makes_the_passages_stale_and_a_forced_run_replaces_them(test_db, embedded):
    doc_id = await _document(test_db, ["Old text. " * 50])
    await get_chunks(_client(), TEST_TEAM_ID, doc_id)
    await _ocr(doc_id, ["New text about a hailstorm. " * 50])
    chunks = await get_chunks(_client(), TEST_TEAM_ID, doc_id)
    assert all("hailstorm" in c.text for c in chunks)
    forced_calls = len(embedded)
    await get_chunks(_client(), TEST_TEAM_ID, doc_id, force=True)
    row = await test_db.kb_docs.find_one({"_id": doc_id})
    assert row["status"] == "completed" and len(embedded) == forced_calls  # same text: reused


@pytest.mark.asyncio
async def test_a_chunking_change_makes_the_passages_stale(test_db, embedded):
    doc_id = await _document(test_db, [PARA * 30])
    standard = await get_chunks(_client(), TEST_TEAM_ID, doc_id)
    await test_db.teams.update_one({"_id": ObjectId(TEST_TEAM_ID)}, {"$set": {"kb_config": {"chunking": {"preset": "short"}}}})
    short = await get_chunks(_client(), TEST_TEAM_ID, doc_id)
    assert len(short) > len(standard)


@pytest.mark.asyncio
async def test_a_model_change_keeps_the_passages_and_embeds_them_again(test_db, embedded):
    doc_id = await _document(test_db, [PARA * 20])
    before = await get_chunks(_client(), TEST_TEAM_ID, doc_id)
    await test_db.teams.update_one({"_id": ObjectId(TEST_TEAM_ID)}, {"$set": {"kb_config": {"embedding_model": OPENAI_SMALL.id}}})
    calls = len(embedded)
    after = await get_chunks(_client(), TEST_TEAM_ID, doc_id)
    assert [c.text for c in after] == [c.text for c in before] and len(embedded) > calls
    stored = await test_db[f"kb_chunks_{TEST_TEAM_ID}"].find({"document_id": doc_id}).to_list(None)
    assert all(c["model"] == OPENAI_SMALL.id and len(c["embedding"]) == 1536 for c in stored)
    assert (await test_db.kb_docs.find_one({"_id": doc_id}))["model"] == OPENAI_SMALL.id


@pytest.mark.asyncio
async def test_a_document_with_no_text_is_skipped(test_db, embedded):
    doc_id = await _document(test_db, ["", "   "])
    assert await get_chunks(_client(), TEST_TEAM_ID, doc_id) == []
    row = await test_db.kb_docs.find_one({"_id": doc_id})
    assert row["status"] == "skipped" and row["chunk_count"] == 0 and embedded == []


@pytest.mark.asyncio
async def test_a_failed_embedding_is_recorded_and_retried(test_db, embedded, monkeypatch):
    doc_id = await _document(test_db, [PARA * 10])

    async def down(analytiq_client, model, texts, **extra):
        raise RuntimeError("the model is down")

    good = ad.llm.aembedding
    monkeypatch.setattr(ad.llm, "aembedding", down)
    with pytest.raises(RuntimeError):
        await get_chunks(_client(), TEST_TEAM_ID, doc_id)
    row = await test_db.kb_docs.find_one({"_id": doc_id})
    assert row["status"] == "failed" and "down" in row["error"]
    monkeypatch.setattr(ad.llm, "aembedding", good)
    assert await get_chunks(_client(), TEST_TEAM_ID, doc_id)
    assert (await test_db.kb_docs.find_one({"_id": doc_id}))["status"] == "completed"


@pytest.mark.asyncio
async def test_the_job_indexes_a_document_and_ends_quietly_for_a_deleted_one(test_db, embedded):
    doc_id = await _document(test_db, [PARA * 10])
    await ad.kb.queue_index(_client(), TEST_TEAM_ID, [doc_id])
    assert (await test_db.kb_docs.find_one({"_id": doc_id}))["status"] == "queued"
    msg = await ad.queue.recv_msg(_client(), "kb_index")
    await ad.msg_handlers.process_kb_index_msg(_client(), msg)
    assert (await test_db.kb_docs.find_one({"_id": doc_id}))["status"] == "completed"
    await ad.queue.send_msg(_client(), "kb_index", msg={"document_id": str(ObjectId())})
    msg = await ad.queue.recv_msg(_client(), "kb_index")
    await ad.msg_handlers.process_kb_index_msg(_client(), msg)  # no document: nothing to do


@pytest.mark.asyncio
async def test_a_deleted_document_takes_its_index_with_it(test_db, embedded, mock_auth):
    doc_id = await _document(test_db, [PARA * 10])
    await get_chunks(_client(), TEST_TEAM_ID, doc_id)
    r = client.delete(f"/v0/teams/{TEST_TEAM_ID}/documents/{doc_id}", headers=get_auth_headers())
    assert r.status_code == 200, r.text
    assert await test_db.kb_docs.find_one({"_id": doc_id}) is None
    assert await test_db[f"kb_chunks_{TEST_TEAM_ID}"].count_documents({"document_id": doc_id}) == 0


@pytest.mark.asyncio
async def test_the_routes_check_the_document_and_the_permission(test_db, embedded, mock_auth):
    doc_id = await _document(test_db, [PARA * 10])
    base = f"/v0/teams/{TEST_TEAM_ID}/knowledge/index"
    assert client.get(f"{base}/{ObjectId()}", headers=get_auth_headers()).status_code == 404
    assert client.post(f"{base}/not-an-id", headers=get_auth_headers()).status_code == 404
    before = client.get(f"{base}/{doc_id}", headers=get_auth_headers()).json()
    assert before["status"] is None and before["current"] is False
    r = client.post(f"{base}/{doc_id}", headers=get_auth_headers())
    assert r.status_code == 200 and r.json() == {"status": "queued", "document_id": doc_id}
    await get_chunks(_client(), TEST_TEAM_ID, doc_id)
    after = client.get(f"{base}/{doc_id}", headers=get_auth_headers()).json()
    assert after["status"] == "completed" and after["current"] is True and after["chunk_count"] > 0
    # Another team's document is not found.
    other = await _document(test_db, [PARA], team_id=str(ObjectId()))
    assert client.get(f"{base}/{other}", headers=get_auth_headers()).status_code == 404


@pytest.mark.asyncio
async def test_settings_changed_during_a_run_queue_it_again(test_db, embedded, monkeypatch):
    doc_id = await _document(test_db, [PARA * 10])
    real = ad.llm.aembedding

    async def changing(analytiq_client, model, texts, **extra):
        await test_db.teams.update_one({"_id": ObjectId(TEST_TEAM_ID)}, {"$set": {"kb_config": {"chunking": {"preset": "long"}}}})
        return await real(analytiq_client, model, texts, **extra)

    monkeypatch.setattr(ad.llm, "aembedding", changing)
    await get_chunks(_client(), TEST_TEAM_ID, doc_id)
    assert (await test_db.kb_docs.find_one({"_id": doc_id}))["status"] == "queued"
    assert await test_db["queues.kb_index"].count_documents({"msg.document_id": doc_id}) == 1


@pytest.mark.asyncio
async def test_a_text_file_needs_no_ocr(test_db, embedded):
    doc_id = ObjectId()
    await ad.common.save_file_async(
        _client(), f"{doc_id}.txt", (PARA * 10).encode(), {"type": "text/plain"},
        team_id=TEST_TEAM_ID, doc_id=str(doc_id),
    )
    await test_db.docs.insert_one(
        {"_id": doc_id, "team_id": TEST_TEAM_ID, "user_file_name": "notes.txt", "mongo_file_name": f"{doc_id}.txt",
         "pdf_file_name": f"{doc_id}.pdf", "upload_date": datetime.now(UTC), "tag_ids": []}
    )
    chunks = await get_chunks(_client(), TEST_TEAM_ID, str(doc_id))
    assert chunks and "pipe burst" in chunks[0].text
