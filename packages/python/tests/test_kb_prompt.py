"""Prompts that use the knowledge base (delta's ``tests/test_kb_prompt.py``, on MongoDB:
docs/knowledge_base_scope_plan.md).

The model is a scripted fake of ``_litellm_acompletion_with_retry``: a call with the tool answers with
the searches of the script, the final (structured) call answers with JSON. The searched documents are
indexed for real with a fake embedding model; the search itself is patched (no search engine)."""

import json
from datetime import UTC, datetime
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from bson import ObjectId

import analytiq_data as ad
from analytiq_data.kb.service import Hit
from tests.conftest_utils import TEST_TEAM_ID, client, get_auth_headers

pytestmark = pytest.mark.ci

BASE = f"/v0/teams/{TEST_TEAM_ID}"


def _hit(doc):
    return Hit(document_id=doc, chunk_index=0, content="The deductible is 500 dollars.", document_name="policy.pdf",
               case_id=None, page_start=1, page_end=1, heading_path=None, chunk_type="prose", is_matched=True, relevance=0.8)


class Model:
    """Calls with tools pop a round of ``searches`` (an empty round answers ``done``); the final call
    answers ``answer``. Records every call."""

    def __init__(self, *searches, answer='{"deductible": "500"}'):
        self.searches = [list(s) for s in searches]
        self.answer = answer
        self.calls: list[dict] = []

    async def __call__(self, analytiq_client, model, messages, api_key, response_format=None, tools=None, tool_choice=None, **kw):
        self.calls.append({"messages": [dict(m) for m in messages], "tools": tools, "response_format": response_format})
        if tools:
            queries = self.searches.pop(0) if self.searches else []
            calls = [SimpleNamespace(id=f"c{i}", function=SimpleNamespace(name="search_knowledge_base", arguments=json.dumps({"query": q})))
                     for i, q in enumerate(queries)]
            message = SimpleNamespace(content=None if calls else "done", tool_calls=calls)
        else:
            message = SimpleNamespace(content=self.answer, tool_calls=None)
        return SimpleNamespace(choices=[SimpleNamespace(message=message)], usage=SimpleNamespace(prompt_tokens=10, completion_tokens=5))


@pytest.fixture
def harness(monkeypatch):
    monkeypatch.setattr(ad.payments, "check_spu_limits", AsyncMock(return_value=True))
    monkeypatch.setattr(ad.payments, "record_spu_usage", AsyncMock(return_value=None))
    monkeypatch.setattr("litellm.completion_cost", lambda **kw: 0.0)
    searched: list[dict] = []

    async def fake_search(analytiq_client, team_id, scopes, query, cfg, *, top_k, skip, neighbors, docs=None):
        searched.append({"scopes": scopes, "query": query, "top_k": top_k})
        return [] if "nothing" in query else [_hit("d1")]

    monkeypatch.setattr("analytiq_data.kb.chat.search", fake_search)
    prepared: list[list] = []

    async def fake_prepare(analytiq_client, team_id, scopes):
        prepared.append(scopes)
        return []

    monkeypatch.setattr("analytiq_data.kb.prompt.prepare_scopes", fake_prepare)

    def install(model: Model):
        monkeypatch.setattr("analytiq_data.llm.llm._litellm_acompletion_with_retry", model)
        model.searched, model.prepared = searched, prepared
        return model

    return install


async def _doc(test_db, *, case_id=None, tags=()) -> str:
    doc_id = ObjectId()
    await test_db.docs.insert_one({"_id": doc_id, "team_id": TEST_TEAM_ID, "user_file_name": "claim.pdf", "pdf_file_name": "claim.pdf",
                                   "mongo_file_name": "claim.pdf", "upload_date": datetime.now(UTC), "tag_ids": list(tags),
                                   "case_id": case_id, "metadata": {}, "page_count": 1, "state": "ocr_completed"})
    await ad.ocr.save_ocr_text(ad.common.get_analytiq_client(), str(doc_id), "Claim for water damage.")
    return str(doc_id)


async def _kb(test_db) -> str:
    tag = str((await test_db.tags.insert_one({"team_id": TEST_TEAM_ID, "name": "policies"})).inserted_id)
    r = client.post(f"{BASE}/knowledge-bases", json={"name": "Policies", "tag_ids": [tag]}, headers=get_auth_headers())
    assert r.status_code == 200, r.text
    return r.json()["id"]


def _prompt(knowledge: dict | None) -> str:
    body = {"name": f"P{ObjectId()}", "content": "What is the deductible?", "model": "gpt-4o", "include": {"ocr_text": True, "pdf": False}}
    if knowledge is not None:
        body["knowledge"] = knowledge
    r = client.post(f"{BASE}/prompts", json=body, headers=get_auth_headers())
    assert r.status_code == 200, r.text
    return r.json()["prompt_revid"]


async def _run(doc_id: str, revid: str):
    return await ad.llm.run_llm(ad.common.get_analytiq_client(), doc_id, revid, force=True)


@pytest.mark.asyncio
async def test_the_model_searches_the_knowledge_base_and_the_answer_gets_the_passages(test_db, mock_auth, setup_test_models, harness):
    model = harness(Model(["deductible amount"]))
    doc = await _doc(test_db)
    revid = _prompt({"knowledge_base_id": await _kb(test_db)})
    assert await _run(doc, revid) == {"deductible": "500"}
    assert model.searched[0]["query"] == "deductible amount"
    final = model.calls[-1]
    assert final["tools"] is None
    assert any(m["role"] == "user" and "[1] policy.pdf, page 1" in str(m["content"]) for m in final["messages"])
    run = await test_db.llm_runs.find_one({"document_id": doc, "prompt_revid": revid})
    assert run["run"]["knowledge"]["queries"][0]["query"] == "deductible amount" and len(run["run"]["knowledge"]["sources"]) == 1


@pytest.mark.asyncio
async def test_a_prompt_without_knowledge_is_run_as_before(test_db, mock_auth, setup_test_models, harness):
    model = harness(Model())
    doc = await _doc(test_db)
    await _run(doc, _prompt(None))
    assert len(model.calls) == 1 and model.calls[0]["tools"] is None and model.searched == []


@pytest.mark.asyncio
async def test_nothing_found_runs_the_answer_without_passages(test_db, mock_auth, setup_test_models, harness):
    model = harness(Model(["nothing here"]))
    doc = await _doc(test_db)
    await _run(doc, _prompt({"knowledge_base_id": await _kb(test_db)}))
    assert not any("Passages from the team" in str(m["content"]) for m in model.calls[-1]["messages"])


@pytest.mark.asyncio
async def test_a_knowledge_base_can_be_limited_to_the_documents_case(test_db, mock_auth, setup_test_models, harness):
    model = harness(Model(["x"], [], ["x"], [], ["x"], []))  # a search, then done, in each of three runs
    kb = await _kb(test_db)
    in_case = await _doc(test_db, case_id="CASE-9")
    await _run(in_case, _prompt({"knowledge_base_id": kb, "same_case": True}))
    assert model.searched[0]["scopes"][1].case_ids == ["CASE-9"]
    alone = await _doc(test_db)
    await _run(alone, _prompt({"knowledge_base_id": kb, "same_case": True}))
    assert model.searched[1]["scopes"][1].doc_ids == [alone]  # no case: only itself
    await _run(alone, _prompt({"knowledge_base_id": kb}))
    assert len(model.searched[2]["scopes"]) == 1  # without the case limit: the whole knowledge base


@pytest.mark.asyncio
async def test_the_top_k_of_the_prompt_is_the_default(test_db, mock_auth, setup_test_models, harness):
    model = harness(Model(["x"]))
    doc = await _doc(test_db)
    await _run(doc, _prompt({"knowledge_base_id": await _kb(test_db), "top_k": 8}))
    assert model.searched[0]["top_k"] == 8


@pytest.mark.asyncio
async def test_documents_not_indexed_are_prepared_by_the_run(test_db, mock_auth, setup_test_models, harness):
    model = harness(Model(["x"]))
    doc = await _doc(test_db)
    await _run(doc, _prompt({"knowledge_base_id": await _kb(test_db)}))
    assert len(model.prepared) == 1


@pytest.mark.asyncio
async def test_a_model_that_cannot_call_functions_runs_without_the_knowledge(test_db, mock_auth, setup_test_models, harness, monkeypatch):
    model = harness(Model(["x"]))
    monkeypatch.setattr("litellm.supports_function_calling", lambda **kw: False)
    doc = await _doc(test_db)
    revid = _prompt({"knowledge_base_id": await _kb(test_db)})
    await _run(doc, revid)
    assert len(model.calls) == 1 and model.searched == []
    run = await test_db.llm_runs.find_one({"document_id": doc, "prompt_revid": revid})
    assert "does not support function calling" in run["run"]["knowledge"]["notes"][0]


@pytest.mark.asyncio
async def test_an_older_version_that_names_a_deleted_knowledge_base_fails_the_run(test_db, mock_auth, setup_test_models, harness):
    harness(Model())
    doc = await _doc(test_db)
    kb = await _kb(test_db)
    revid = _prompt({"knowledge_base_id": kb})
    await test_db.knowledge_bases.delete_one({"_id": ObjectId(kb)})
    with pytest.raises(ad.kb.prompt.KnowledgeUnavailable, match="no longer exists"):
        await _run(doc, revid)


@pytest.mark.asyncio
async def test_a_run_that_needs_more_ocr_than_allowed_fails_and_says_so(test_db, mock_auth, setup_test_models):
    tag = str((await test_db.tags.insert_one({"team_id": TEST_TEAM_ID, "name": "big"})).inserted_id)
    await test_db.docs.insert_one({"_id": ObjectId(), "team_id": TEST_TEAM_ID, "user_file_name": "big.pdf", "pdf_file_name": "big.pdf",
                                   "upload_date": datetime.now(UTC), "tag_ids": [tag], "page_count": 400})
    from analytiq_data.kb import Scope

    with pytest.raises(ad.kb.prompt.KnowledgeUnavailable, match="OCR of 400 pages"):
        await ad.kb.prompt.prepare_scopes(ad.common.get_analytiq_client(), TEST_TEAM_ID, [Scope(tag_ids=[tag])])
    await test_db.docs.update_one({"tag_ids": tag}, {"$set": {"page_count": 6000}})
    with pytest.raises(ad.kb.prompt.KnowledgeUnavailable, match="narrow it"):
        await ad.kb.prompt.prepare_scopes(ad.common.get_analytiq_client(), TEST_TEAM_ID, [Scope(tag_ids=[tag])])


@pytest.mark.asyncio
async def test_a_prompt_keeps_its_knowledge_and_a_change_is_a_new_version(test_db, mock_auth, setup_test_models):
    kb = await _kb(test_db)
    r = client.post(f"{BASE}/prompts", json={"name": "K", "content": "x", "knowledge": {"knowledge_base_id": kb}}, headers=get_auth_headers())
    prompt = r.json()
    assert prompt["knowledge"]["knowledge_base_id"] == kb and prompt["prompt_version"] == 1
    same = client.put(f"{BASE}/prompts/{prompt['prompt_id']}", json={"name": "K", "content": "x", "knowledge": {"knowledge_base_id": kb}}, headers=get_auth_headers())
    assert same.json()["prompt_version"] == 1
    changed = client.put(f"{BASE}/prompts/{prompt['prompt_id']}", json={"name": "K", "content": "x", "knowledge": {"knowledge_base_id": kb, "same_case": True}}, headers=get_auth_headers())
    assert changed.json()["prompt_version"] == 2 and changed.json()["knowledge"]["same_case"] is True
