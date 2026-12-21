"""Scopes, coverage, preparation, eviction and the hybrid search (delta's ``tests/test_kb_search.py``,
on MongoDB: docs/knowledge_base_scope_plan.md).

The first part needs no search engine. The searches (``kb_slow``) use MongoDB Search (mongot), with
an embedding model that is a fake: a passage's vector counts its words by concept (water, fire, money,
...), so "flood" finds a passage about a burst pipe without a word in common."""

import asyncio
import re
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from bson import ObjectId

import analytiq_data as ad
from analytiq_data.kb import EMBEDDING_MODELS, Scope, ScopeTooLarge
from analytiq_data.kb.index import get_chunks, team_kb_config
from analytiq_data.kb.scope import scope_filter
from analytiq_data.kb.service import check_scope_size, coverage, evict, mark_used, prepare
from analytiq_data.kb_search_index_ensure import list_kb_search_indexes
from tests.conftest_utils import TEST_TEAM_ID, client, get_auth_headers, get_token_headers

CONCEPTS = [
    {"water", "flood", "pipe", "leak", "burst", "flooded", "plumbing"},
    {"fire", "smoke", "burned", "flames", "blaze"},
    {"money", "payment", "paid", "invoice", "premium", "dollars"},
    {"car", "vehicle", "collision", "driver", "bumper"},
]


def _vector(text: str, width: int) -> list[float]:
    words = re.findall(r"[a-z]+", text.lower())
    v = [0.01] * width
    for i, group in enumerate(CONCEPTS):
        v[i] += sum(1.0 for w in words if w in group)
    return v


@pytest.fixture
def embedded(monkeypatch):
    async def fake(analytiq_client, model, texts, **extra):
        width = EMBEDDING_MODELS[model].width
        return SimpleNamespace(
            data=[{"index": i, "embedding": _vector(t, width)} for i, t in enumerate(texts)],
            usage=SimpleNamespace(total_tokens=len(texts)),
        )

    monkeypatch.setattr(ad.llm, "aembedding", fake)
    monkeypatch.setattr(ad.payments, "check_spu_limits", AsyncMock(return_value=True))
    monkeypatch.setattr(ad.payments, "record_spu_usage", AsyncMock(return_value=None))


@pytest.fixture
def no_search_indexes(monkeypatch):
    monkeypatch.setattr("analytiq_data.kb.index.ensure_team_kb_search_indexes", AsyncMock(return_value="ok"))


def _client():
    return ad.common.get_analytiq_client()


async def _doc(test_db, pages, *, team_id=TEST_TEAM_ID, tags=(), case_id=None, metadata=None, page_count=None,
               name="doc.pdf", upload_date=None, pdf=True) -> str:
    doc_id = ObjectId()
    await test_db.docs.insert_one(
        {
            "_id": doc_id,
            "team_id": team_id,
            "user_file_name": name,
            "mongo_file_name": f"{doc_id}.pdf",
            "pdf_file_name": f"{doc_id}.pdf" if pdf else None,
            "upload_date": upload_date or datetime.now(UTC),
            "tag_ids": list(tags),
            "case_id": case_id,
            "metadata": metadata or {},
            "page_count": page_count or max(1, len(pages or [])),
        }
    )
    if pages:
        await ad.ocr.save_ocr_json(
            _client(), str(doc_id), {"pages": [{"index": i, "markdown": p} for i, p in enumerate(pages)]},
            metadata={"ocr_type": "mistral"},
        )
    return str(doc_id)


# -- scopes, without a search engine ---------------------------------------------------------------


def test_a_scope_must_name_something_and_is_validated():
    with pytest.raises(ValueError):
        Scope()
    with pytest.raises(ValueError):
        Scope(tag_ids=["not-an-id"])
    with pytest.raises(ValueError):
        Scope.model_validate({"filter": {"metadata": {"a.b": "x"}}})  # a dot is a MongoDB path
    with pytest.raises(ValueError):
        Scope.model_validate({"filter": {"metadata": {"amount": {"gte": 1, "lte": "9"}}}})
    assert Scope.model_validate({"filter": {"metadata": {"claim type": "auto"}}})


@pytest.mark.asyncio
async def test_the_scope_parts_choose_the_documents(test_db):
    t1, t2 = str(ObjectId()), str(ObjectId())
    case = "CASE-1"
    await test_db.cases.insert_one({"team_id": TEST_TEAM_ID, "case_id": case, "metadata": {"state": "MA"}})
    a = await _doc(test_db, None, tags=[t1], case_id=case, metadata={"amount": "120", "type": "auto"})
    b = await _doc(test_db, None, tags=[t1, t2], metadata={"amount": "1500", "type": "home"})
    c = await _doc(test_db, None, tags=[t2], metadata={"amount": "abc"}, upload_date=datetime.now(UTC) - timedelta(days=30))
    other_team = await _doc(test_db, None, team_id=str(ObjectId()), tags=[t1])

    async def ids(**scope):
        query = await scope_filter(test_db, TEST_TEAM_ID, Scope.model_validate(scope))
        return {str(d["_id"]) async for d in test_db.docs.find(query, {"_id": 1})}

    assert await ids(tag_ids=[t1]) == {a, b}
    assert await ids(tag_ids=[t1, t2], tag_match="all") == {b}
    assert await ids(case_ids=[case]) == {a}
    assert await ids(doc_ids=[c, other_team]) == {c}  # never another team's
    assert await ids(filter={"metadata": {"type": "home"}}) == {b}
    assert await ids(filter={"metadata": {"amount": {"gte": 100, "lte": 1000}}}) == {a}  # numbers as numbers
    assert await ids(filter={"case_metadata": {"state": "MA"}}) == {a}
    assert await ids(filter={"upload_date_from": (datetime.now(UTC) - timedelta(days=1)).isoformat()}) == {a, b}
    # Several scopes are ANDed: a knowledge base's and the request's.
    query = await scope_filter(test_db, TEST_TEAM_ID, [Scope(tag_ids=[t1]), Scope(tag_ids=[t2])])
    assert {str(d["_id"]) async for d in test_db.docs.find(query)} == {b}


@pytest.mark.asyncio
async def test_a_scope_over_the_page_limit_is_refused(test_db):
    tag = str(ObjectId())
    await _doc(test_db, None, tags=[tag], page_count=4000)
    await _doc(test_db, None, tags=[tag], page_count=2000)
    cfg = await team_kb_config(_client(), TEST_TEAM_ID)
    with pytest.raises(ScopeTooLarge, match="6,000 pages in 2 documents; narrow it to 5,000"):
        await check_scope_size(_client(), TEST_TEAM_ID, Scope(tag_ids=[tag]), cfg)


@pytest.mark.asyncio
async def test_coverage_and_preparation(test_db, embedded, no_search_indexes):
    tag = str(ObjectId())
    indexed = await _doc(test_db, ["Water damage. " * 40], tags=[tag])
    await get_chunks(_client(), TEST_TEAM_ID, indexed)
    with_ocr = await _doc(test_db, ["Fire report. " * 40], tags=[tag], page_count=3)
    no_ocr = await _doc(test_db, None, tags=[tag], page_count=150)
    converting = await _doc(test_db, None, tags=[tag], pdf=False)
    cfg = await team_kb_config(_client(), TEST_TEAM_ID)
    scope = Scope(tag_ids=[tag])
    found = await coverage(_client(), TEST_TEAM_ID, scope, cfg)
    assert found["documents"]["total"] == 4 and found["documents"]["indexed"] == 1
    assert found["documents"]["not_indexed"] == 2 and found["documents"]["not_ready"] == 1
    assert found["ocr"] == {"documents": 1, "pages": 150, "uncounted_documents": 1}
    result = await prepare(_client(), TEST_TEAM_ID, scope, cfg, confirm=False)
    assert result["status"] == "queued" and result["queued"] == 2  # within the OCR allowance: it just runs
    queued = {m["msg"]["document_id"] async for m in test_db["queues.kb_index"].find({})}
    assert queued == {with_ocr, no_ocr} and converting not in queued
    assert (await coverage(_client(), TEST_TEAM_ID, scope, cfg))["documents"]["indexing"] == 2
    # Nothing left to do: ready.
    assert (await prepare(_client(), TEST_TEAM_ID, Scope(doc_ids=[indexed]), cfg, confirm=False))["status"] == "ready"


@pytest.mark.asyncio
async def test_a_scopes_documents_are_listed_with_their_states(test_db, embedded, no_search_indexes, mock_auth):
    tag = str((await test_db.tags.insert_one({"team_id": TEST_TEAM_ID, "name": "water"})).inserted_id)
    start = datetime.now(UTC) - timedelta(days=3)
    indexed = await _doc(test_db, ["Water damage. " * 40], tags=[tag], name="a.pdf", upload_date=start)
    await get_chunks(_client(), TEST_TEAM_ID, indexed)
    waiting = await _doc(test_db, None, tags=[tag], page_count=4, name="b.pdf", upload_date=start + timedelta(days=1))
    converting = await _doc(test_db, None, tags=[tag], pdf=False, name="c.docx", upload_date=start + timedelta(days=2))
    await _doc(test_db, ["Elsewhere."], tags=[str(ObjectId())])  # not in the scope

    base = f"/v0/teams/{TEST_TEAM_ID}"
    r = client.post(f"{base}/knowledge/documents", json={"scope": {"tag_ids": [tag]}}, headers=get_auth_headers())
    assert r.status_code == 200, r.text
    body = r.json()
    assert [d["document_id"] for d in body["documents"]] == [indexed, waiting, converting]  # oldest first
    assert [d["state"] for d in body["documents"]] == ["indexed", "not_indexed", "not_ready"]
    first = body["documents"][0]
    assert first["document_name"] == "a.pdf" and first["chunk_count"] > 0 and first["completed_at"]
    assert body["documents"][1]["page_count"] == 4 and body["documents"][1]["chunk_count"] is None
    assert body["total_count"] == 3 and body["counts"]["indexed"] == 1 and body["counts"]["not_ready"] == 1

    # Only some states, and paging: total_count is after the filter, counts before it.
    r = client.post(f"{base}/knowledge/documents", json={"scope": {"tag_ids": [tag]}, "states": ["not_indexed", "not_ready"], "limit": 1, "skip": 1}, headers=get_auth_headers())
    body = r.json()
    assert [d["document_id"] for d in body["documents"]] == [converting] and body["total_count"] == 2 and body["counts"]["indexed"] == 1
    bad = client.post(f"{base}/knowledge/documents", json={"scope": {"tag_ids": [tag]}, "states": ["lost"]}, headers=get_auth_headers())
    assert bad.status_code == 400

    # A knowledge base lists what its scope matches now.
    r = client.post(f"{base}/knowledge-bases", json={"name": "Water", "scope": {"tag_ids": [tag]}}, headers=get_auth_headers())
    assert r.status_code == 200, r.text
    kb = r.json()
    r = client.get(f"{base}/knowledge-bases/{kb['id']}/documents", params={"states": "indexed,failed"}, headers=get_auth_headers())
    assert r.status_code == 200, r.text
    assert [d["document_id"] for d in r.json()["documents"]] == [indexed]


@pytest.mark.asyncio
async def test_a_documents_passages_are_listed_in_order(test_db, embedded, no_search_indexes, mock_auth):
    doc = await _doc(test_db, ["# Policy\n\n" + "Water damage is covered. " * 300, "Fire is excluded. " * 200])
    base = f"/v0/teams/{TEST_TEAM_ID}/knowledge/index/{doc}/passages"
    empty = client.get(base, headers=get_auth_headers()).json()
    assert empty["passages"] == [] and empty["total_count"] == 0  # not indexed yet
    await get_chunks(_client(), TEST_TEAM_ID, doc)
    whole = client.get(base, params={"limit": 500}, headers=get_auth_headers()).json()
    passages = whole["passages"]
    assert whole["total_count"] == len(passages) > 2
    assert [p["chunk_index"] for p in passages] == list(range(len(passages)))
    assert passages[0]["page_start"] == 1 and passages[-1]["page_end"] == 2
    assert all(p["content"] and p["token_count"] > 0 and p["chunk_type"] for p in passages)
    assert "embedding" not in passages[0]
    page = client.get(base, params={"skip": 1, "limit": 1}, headers=get_auth_headers()).json()
    assert [p["chunk_index"] for p in page["passages"]] == [1] and page["total_count"] == whole["total_count"]
    assert client.get(f"/v0/teams/{TEST_TEAM_ID}/knowledge/index/{ObjectId()}/passages", headers=get_auth_headers()).status_code == 404


@pytest.mark.asyncio
async def test_a_match_next_to_a_better_match_stays_a_match(test_db, embedded, no_search_indexes, monkeypatch):
    """Two adjacent passages both match: the second is listed as a match with its own rank (it used to
    be listed as the first one's neighbour, and then dropped as a match)."""
    doc = await _doc(test_db, ["Water damage. " * 300, "Fire damage. " * 300, "Theft. " * 300])
    await get_chunks(_client(), TEST_TEAM_ID, doc)
    n = await test_db[f"kb_chunks_{TEST_TEAM_ID}"].count_documents({"document_id": doc})
    assert n >= 4

    async def best(chunks, query, vector, doc_ids, *, top_k, skip):
        return [
            {"document_id": doc, "chunk_index": 1, "score": 0.03, "matched_by": ["lexical", "semantic"]},
            {"document_id": doc, "chunk_index": 2, "score": 0.02, "matched_by": ["semantic"]},
        ]

    monkeypatch.setattr(ad.kb.service, "best_passages", best)
    cfg = await team_kb_config(_client(), TEST_TEAM_ID)
    hits = await ad.kb.service.search(_client(), TEST_TEAM_ID, Scope(doc_ids=[doc]), "damage", cfg, top_k=2, skip=0, neighbors=1)
    by_index = {h.chunk_index: h for h in hits}
    assert [h.chunk_index for h in hits] == [0, 1, 2, 3]
    assert (by_index[1].rank, by_index[1].matched_by) == (1, ("lexical", "semantic"))
    assert (by_index[2].is_matched, by_index[2].rank, by_index[2].matched_by) == (True, 2, ("semantic",))
    assert by_index[0].neighbor_of == 1 and by_index[3].neighbor_of == 2
    assert not by_index[0].is_matched and by_index[0].rank is None


@pytest.mark.asyncio
async def test_a_preparation_over_the_ocr_allowance_asks_first(test_db):
    tag = str(ObjectId())
    await _doc(test_db, None, tags=[tag], page_count=300)
    cfg = await team_kb_config(_client(), TEST_TEAM_ID)
    asked = await prepare(_client(), TEST_TEAM_ID, Scope(tag_ids=[tag]), cfg, confirm=False)
    assert asked["status"] == "confirmation_required" and asked["queued"] == 0
    assert (await prepare(_client(), TEST_TEAM_ID, Scope(tag_ids=[tag]), cfg, confirm=True))["queued"] == 1


@pytest.mark.asyncio
async def test_a_failed_document_is_prepared_again_and_one_with_no_text_is_skipped(test_db, embedded, no_search_indexes):
    tag = str(ObjectId())
    failed = await _doc(test_db, ["x"], tags=[tag])
    empty = await _doc(test_db, ["   "], tags=[tag])
    await test_db.kb_docs.insert_one({"_id": failed, "team_id": TEST_TEAM_ID, "status": "failed", "error": "boom"})
    await get_chunks(_client(), TEST_TEAM_ID, empty)
    cfg = await team_kb_config(_client(), TEST_TEAM_ID)
    found = await coverage(_client(), TEST_TEAM_ID, Scope(tag_ids=[tag]), cfg)
    assert (found["documents"]["failed"], found["documents"]["skipped"]) == (1, 1)
    assert (await prepare(_client(), TEST_TEAM_ID, Scope(tag_ids=[tag]), cfg, confirm=False))["queued"] == 1


@pytest.mark.asyncio
async def test_unused_documents_are_evicted_and_come_back_cheaply(test_db, embedded, no_search_indexes):
    old = await _doc(test_db, ["Water damage. " * 40])
    kept = await _doc(test_db, ["Fire damage. " * 40])
    fresh = await _doc(test_db, ["Car damage. " * 40])
    for d in (old, kept, fresh):
        await get_chunks(_client(), TEST_TEAM_ID, d)
    long_ago = datetime.now(UTC) - timedelta(days=60)
    await test_db.kb_docs.update_many({"_id": {"$in": [old, kept]}}, {"$set": {"completed_at": long_ago}})
    await test_db.kb_pins.insert_one({"team_id": TEST_TEAM_ID, "tag_id": str(ObjectId()), "document_id": kept})
    cfg = await team_kb_config(_client(), TEST_TEAM_ID)
    assert await evict(_client(), TEST_TEAM_ID, cfg) == 1
    row = await test_db.kb_docs.find_one({"_id": old})
    assert row["status"] == "evicted" and row["chunk_count"] is None
    assert await test_db[f"kb_chunks_{TEST_TEAM_ID}"].count_documents({"document_id": old}) == 0
    # The OCR stays: indexing it again only embeds.
    assert await get_chunks(_client(), TEST_TEAM_ID, old)
    assert await evict(_client(), TEST_TEAM_ID, cfg) == 0


@pytest.mark.asyncio
async def test_a_search_marks_the_documents_it_used(test_db, embedded, no_search_indexes):
    doc = await _doc(test_db, ["Water damage. " * 40])
    await get_chunks(_client(), TEST_TEAM_ID, doc)
    await mark_used(_client(), [doc])
    first = (await test_db.kb_docs.find_one({"_id": doc}))["last_used_at"]
    await mark_used(_client(), [doc])  # within the hour: not written again
    assert (await test_db.kb_docs.find_one({"_id": doc}))["last_used_at"] == first


@pytest.mark.asyncio
async def test_a_viewer_searches_but_cannot_prepare_and_a_stranger_sees_nothing(test_db, team_and_users):
    team_id = team_and_users["team_id"]
    tag = await test_db.tags.insert_one({"team_id": team_id, "name": "t"})
    body = {"scope": {"tag_ids": [str(tag.inserted_id)]}}
    await test_db.teams.update_one(
        {"_id": ObjectId(team_id), "members.user_id": team_and_users["member"]["id"]},
        {"$set": {"members.$.permission_group_ids": ["viewer"]}},
    )
    viewer = get_token_headers(team_and_users["member"]["token"])
    stranger = get_token_headers(team_and_users["outsider"]["token"])
    assert client.post(f"/v0/teams/{team_id}/knowledge/coverage", json=body, headers=viewer).status_code == 200
    assert client.post(f"/v0/teams/{team_id}/knowledge/prepare", json=body, headers=viewer).status_code == 403
    assert client.post(f"/v0/teams/{team_id}/knowledge/coverage", json=body, headers=stranger).status_code == 403


# -- searches, with MongoDB Search --------------------------------------------------------------------


async def _wait_until_searchable(test_db, query: str, timeout: float = 120.0) -> None:
    """Wait until both search indexes answer (mongot builds them, then catches up)."""
    collection = test_db[f"kb_chunks_{TEST_TEAM_ID}"]
    deadline = asyncio.get_event_loop().time() + timeout
    while asyncio.get_event_loop().time() < deadline:
        found = await list_kb_search_indexes(test_db, collection.name)
        statuses = {name for name, _ in (found or {}).items()}
        if {"kb_vector_index", "kb_lexical_index"} <= statuses:
            try:
                hits = await collection.aggregate(
                    [{"$search": {"index": "kb_lexical_index", "text": {"query": query, "path": "chunk_text"}}}, {"$limit": 1}]
                ).to_list(None)
                if hits:
                    return
            except Exception:
                pass
        await asyncio.sleep(1)
    raise TimeoutError("MongoDB Search did not become ready")


async def _indexed_corpus(test_db) -> dict:
    tag, other = str(ObjectId()), str(ObjectId())
    docs = {
        "pipe": await _doc(test_db, ["A pipe burst in the basement and the plumbing leaked for days. " * 6], tags=[tag], name="pipe.pdf"),
        "fire": await _doc(test_db, ["Smoke and flames burned the garage. " * 6], tags=[tag], name="fire.pdf"),
        "code": await _doc(test_db, ["Claim number CLM-20931 was paid in full. " * 6], tags=[tag], name="code.pdf"),
        "outside": await _doc(test_db, ["A pipe burst in the kitchen. " * 6], tags=[other], name="outside.pdf"),
    }
    for d in docs.values():
        await get_chunks(_client(), TEST_TEAM_ID, d)
    await _wait_until_searchable(test_db, "burned")
    return {"tag": tag, "docs": docs}


@pytest.mark.kb_slow
@pytest.mark.asyncio
async def test_the_hybrid_finds_by_words_and_by_meaning_and_stays_in_scope(test_db, embedded, mock_auth):
    corpus = await _indexed_corpus(test_db)
    url = f"/v0/teams/{TEST_TEAM_ID}/knowledge/search"
    scope = {"tag_ids": [corpus["tag"]]}

    r = client.post(url, json={"query": "CLM-20931", "scope": scope}, headers=get_auth_headers())
    assert r.status_code == 200, r.text
    assert r.json()["results"][0]["source"] == "code.pdf"  # a code, by its words
    first = r.json()["results"][0]
    assert first["rank"] == 1 and "lexical" in first["matched_by"] and first["neighbor_of"] is None

    r = client.post(url, json={"query": "flood", "scope": scope, "top_k": 1}, headers=get_auth_headers())
    assert r.json()["results"][0]["source"] == "pipe.pdf"  # by meaning, no word in common
    assert r.json()["results"][0]["matched_by"] == ["semantic"]

    r = client.post(url, json={"query": "pipe burst", "scope": scope, "top_k": 10}, headers=get_auth_headers())
    body = r.json()
    assert "outside.pdf" not in {h["source"] for h in body["results"]}  # never outside the scope
    assert body["coverage"]["documents"]["indexed"] == 3
    assert {"content", "source", "document_id", "relevance", "chunk_index", "is_matched", "page_start", "page_end",
            "heading_path", "chunk_type", "case_id"} <= set(body["results"][0])

    # The earlier body: metadata_filter's tags.
    r = client.post(url, json={"query": "pipe burst", "metadata_filter": {"tag_ids": {"$in": [corpus["tag"]]}}}, headers=get_auth_headers())
    assert r.status_code == 200 and r.json()["results"]

    # Another team searching the same tag finds nothing of this one's.
    other_team = str(ObjectId())
    hits = await ad.kb.service.search(_client(), other_team, Scope(tag_ids=[corpus["tag"]]), "pipe", await team_kb_config(_client(), other_team),
                                      top_k=5, skip=0, neighbors=0)
    assert hits == []


@pytest.mark.kb_slow
@pytest.mark.asyncio
async def test_neighbouring_passages_come_with_a_match_and_pages_skip(test_db, embedded, mock_auth):
    tag = str(ObjectId())
    pages = [f"Section {i}. " + ("Filler words about the policy. " * 70) for i in range(6)]
    pages[3] = "Section 3. The vehicle collision damaged the bumper. " + ("Filler words about the policy. " * 70)
    doc = await _doc(test_db, pages, tags=[tag], name="long.pdf")
    await get_chunks(_client(), TEST_TEAM_ID, doc)
    await _wait_until_searchable(test_db, "bumper")
    cfg = await team_kb_config(_client(), TEST_TEAM_ID)
    hits = await ad.kb.service.search(_client(), TEST_TEAM_ID, Scope(tag_ids=[tag]), "bumper collision", cfg, top_k=1, skip=0, neighbors=1)
    matched = [h for h in hits if h.is_matched]
    assert len(matched) == 1 and "bumper" in matched[0].content and matched[0].page_start <= 4 <= matched[0].page_end
    assert len(hits) == 3 and {h.chunk_index for h in hits} == {matched[0].chunk_index - 1, matched[0].chunk_index, matched[0].chunk_index + 1}
    assert all(h.relevance is None for h in hits if not h.is_matched)
    assert matched[0].rank == 1 and all(h.neighbor_of == 1 and h.rank is None for h in hits if not h.is_matched)
    page2 = await ad.kb.service.search(_client(), TEST_TEAM_ID, Scope(tag_ids=[tag]), "bumper collision", cfg, top_k=1, skip=1, neighbors=0)
    assert page2 and page2[0].chunk_index != matched[0].chunk_index and page2[0].rank == 2
