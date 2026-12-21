"""Knowledge bases (saved scopes) and chat over a scope (delta's ``tests/test_kb_chat.py``, on MongoDB:
docs/knowledge_base_scope_plan.md).

The model is a scripted fake of ``ad.llm.agent_completion_stream``: each round either answers with text
or asks for searches. The search is patched to return passages, so no search engine is needed."""

import json
from datetime import UTC, datetime
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from bson import ObjectId

import analytiq_data as ad
from analytiq_data.kb.service import Hit
from analytiq_data.kb.tool import MAX_ROUNDS
from tests.conftest_utils import TEST_TEAM_ID, client, get_auth_headers, get_token_headers

pytestmark = pytest.mark.ci

BASE = f"/v0/teams/{TEST_TEAM_ID}"


def _hit(doc="d1", index=0, text="Claims are paid within 30 days.", name="policy.pdf"):
    return Hit(document_id=doc, chunk_index=index, content=text, document_name=name, case_id=None, page_start=2,
               page_end=2, heading_path=None, chunk_type="prose", is_matched=True, relevance=0.9)


class Script:
    """The fake model: ``rounds`` are ``("text", str)`` or ``("search", [query, ...])``; it records the
    messages and tools of every call."""

    def __init__(self, *rounds):
        self.rounds = list(rounds)
        self.calls: list[dict] = []

    async def __call__(self, analytiq_client, model, messages, api_key, tools=None, tool_choice=None, **kw):
        self.calls.append({"model": model, "messages": [dict(m) for m in messages], "tools": tools})
        kind, value = self.rounds.pop(0) if self.rounds else ("text", "Done.")
        if kind == "fail":
            raise RuntimeError(value)
        calls = []
        if kind == "text":
            yield ("content", value)
        else:
            if isinstance(value, tuple):  # a preamble before the searches
                yield ("content", value[0])
                value = value[1]
            for i, q in enumerate(value):
                name, args = (q if isinstance(q, tuple) else ("search_knowledge_base", {"query": q}))
                calls.append(SimpleNamespace(id=f"c{len(self.calls)}{i}", function=SimpleNamespace(name=name, arguments=json.dumps(args))))
        message = SimpleNamespace(content=value if kind == "text" else "", tool_calls=calls)
        yield ("message", message)
        yield ("usage", SimpleNamespace(prompt_tokens=10, completion_tokens=5))


@pytest.fixture
def model(monkeypatch):
    """Install a script; returns a setter."""
    monkeypatch.setattr(ad.payments, "check_spu_limits", AsyncMock(return_value=True))
    monkeypatch.setattr(ad.payments, "record_spu_usage", AsyncMock(return_value=None))
    searched: list[dict] = []

    async def fake_search(analytiq_client, team_id, scopes, query, cfg, *, top_k, skip, neighbors, docs=None):
        searched.append({"team_id": team_id, "scopes": scopes, "query": query, "top_k": top_k})
        return [_hit()] if "nothing" not in query else []

    monkeypatch.setattr("analytiq_data.kb.chat.search", fake_search)

    def install(*rounds):
        script = Script(*rounds)
        script.searched = searched
        monkeypatch.setattr(ad.llm, "agent_completion_stream", script)
        return script

    return install


async def _tag(test_db, name="policies") -> str:
    return str((await test_db.tags.insert_one({"team_id": TEST_TEAM_ID, "name": name})).inserted_id)


async def _doc(test_db, tag, pages=3) -> str:
    doc_id = ObjectId()
    await test_db.docs.insert_one({"_id": doc_id, "team_id": TEST_TEAM_ID, "user_file_name": "p.pdf", "pdf_file_name": "p.pdf",
                                   "upload_date": datetime.now(UTC), "tag_ids": [tag], "page_count": pages})
    return str(doc_id)


def _events(response) -> list[dict]:
    return [json.loads(line[6:]) for line in response.text.splitlines() if line.startswith("data: ")]


# -- knowledge bases ------------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_a_knowledge_base_is_a_saved_scope(test_db, mock_auth):
    tag = await _tag(test_db)
    await _doc(test_db, tag, 3)
    await _doc(test_db, tag, 4)
    r = client.post(f"{BASE}/knowledge-bases", json={"name": "Policies", "tag_ids": [tag], "system_prompt": "Be brief."}, headers=get_auth_headers())
    assert r.status_code == 200, r.text
    kb = r.json()
    assert kb["scope"] == {"tag_ids": [tag]} and kb["tag_ids"] == [tag] and kb["kb_id"] == kb["id"]
    assert (kb["document_count"], kb["page_count"]) == (2, 7)
    listed = client.get(f"{BASE}/knowledge-bases", params={"name_search": "poli"}, headers=get_auth_headers()).json()
    assert listed["total_count"] == 1 and listed["knowledge_bases"][0]["page_count"] == 7
    # Nothing per knowledge base is stored beyond the saved scope.
    stored = await test_db.knowledge_bases.find_one({"_id": ObjectId(kb["id"])})
    assert "chunker_type" not in stored and "embedding_model" not in stored and "status" not in stored


@pytest.mark.asyncio
async def test_a_knowledge_base_needs_a_name_a_scope_and_a_free_name(test_db, mock_auth):
    tag = await _tag(test_db)
    url = f"{BASE}/knowledge-bases"
    assert client.post(url, json={"name": "  ", "tag_ids": [tag]}, headers=get_auth_headers()).status_code == 422
    assert client.post(url, json={"name": "A"}, headers=get_auth_headers()).status_code == 422  # no scope
    assert client.post(url, json={"name": "A", "tag_ids": [str(ObjectId())]}, headers=get_auth_headers()).status_code == 400
    assert client.post(url, json={"name": "A", "tag_ids": [tag]}, headers=get_auth_headers()).status_code == 200
    taken = client.post(url, json={"name": "a", "tag_ids": [tag]}, headers=get_auth_headers())
    assert taken.status_code == 400 and "already exists" in taken.json()["detail"]
    # The old per-KB settings are gone from the API.
    assert client.post(url, json={"name": "B", "tag_ids": [tag], "chunk_size": 100}, headers=get_auth_headers()).status_code == 200


@pytest.mark.asyncio
async def test_tag_ids_on_an_update_replace_the_knowledge_bases_tags(test_db, mock_auth):
    one, two = await _tag(test_db, "one"), await _tag(test_db, "two")
    kb = client.post(f"{BASE}/knowledge-bases", json={"name": "K", "scope": {"tag_ids": [one], "filter": {"metadata": {"type": "auto"}}}}, headers=get_auth_headers()).json()
    r = client.put(f"{BASE}/knowledge-bases/{kb['id']}", json={"tag_ids": [two], "description": "d"}, headers=get_auth_headers())
    assert r.status_code == 200
    assert r.json()["scope"] == {"tag_ids": [two], "filter": {"metadata": {"type": "auto"}}} and r.json()["description"] == "d"


@pytest.mark.asyncio
async def test_a_viewer_uses_knowledge_bases_but_a_builder_makes_them(test_db, team_and_users):
    team_id = team_and_users["team_id"]
    tag = str((await test_db.tags.insert_one({"team_id": team_id, "name": "t"})).inserted_id)
    builder = get_token_headers(team_and_users["member"]["token"])
    r = client.post(f"/v0/teams/{team_id}/knowledge-bases", json={"name": "K", "tag_ids": [tag]}, headers=builder)
    assert r.status_code == 200
    await test_db.teams.update_one({"_id": ObjectId(team_id), "members.user_id": team_and_users["member"]["id"]},
                                   {"$set": {"members.$.permission_group_ids": ["viewer"]}})
    assert client.get(f"/v0/teams/{team_id}/knowledge-bases", headers=builder).status_code == 200
    assert client.post(f"/v0/teams/{team_id}/knowledge-bases", json={"name": "L", "tag_ids": [tag]}, headers=builder).status_code == 403
    stranger = get_token_headers(team_and_users["outsider"]["token"])
    assert client.get(f"/v0/teams/{team_id}/knowledge-bases/{r.json()['id']}", headers=stranger).status_code == 403


@pytest.mark.asyncio
async def test_a_knowledge_base_has_coverage_and_is_prepared(test_db, mock_auth):
    tag = await _tag(test_db)
    doc = await _doc(test_db, tag, 3)
    kb = client.post(f"{BASE}/knowledge-bases", json={"name": "K", "tag_ids": [tag]}, headers=get_auth_headers()).json()
    cov = client.get(f"{BASE}/knowledge-bases/{kb['id']}/coverage", headers=get_auth_headers()).json()
    assert cov["documents"]["not_indexed"] == 1 and cov["ocr"]["pages"] == 3
    prepared = client.post(f"{BASE}/knowledge-bases/{kb['id']}/prepare", json={}, headers=get_auth_headers()).json()
    assert prepared["status"] == "queued" and prepared["queued"] == 1
    assert await test_db["queues.kb_index"].count_documents({"msg.document_id": doc}) == 1


@pytest.mark.asyncio
async def test_a_knowledge_base_a_prompt_uses_cannot_be_deleted(test_db, mock_auth, setup_test_models):
    tag = await _tag(test_db)
    kb = client.post(f"{BASE}/knowledge-bases", json={"name": "K", "tag_ids": [tag]}, headers=get_auth_headers()).json()
    r = client.post(f"{BASE}/prompts", json={"name": "Uses K", "content": "Extract.", "knowledge": {"knowledge_base_id": kb["id"]}}, headers=get_auth_headers())
    assert r.status_code == 200, r.text
    refused = client.delete(f"{BASE}/knowledge-bases/{kb['id']}", headers=get_auth_headers())
    assert refused.status_code == 400 and "Uses K" in refused.json()["detail"]
    client.put(f"{BASE}/prompts/{r.json()['prompt_id']}", json={"name": "Uses K", "content": "Extract."}, headers=get_auth_headers())
    assert client.delete(f"{BASE}/knowledge-bases/{kb['id']}", headers=get_auth_headers()).status_code == 200


@pytest.mark.asyncio
async def test_knowledge_is_checked_when_the_prompt_is_saved(test_db, mock_auth, setup_test_models):
    url = f"{BASE}/prompts"
    old = client.post(url, json={"name": "P", "content": "x", "kb_id": str(ObjectId())}, headers=get_auth_headers())
    assert old.status_code == 400 and "knowledge" in old.json()["detail"]
    unknown = client.post(url, json={"name": "P", "content": "x", "knowledge": {"knowledge_base_id": str(ObjectId())}}, headers=get_auth_headers())
    assert unknown.status_code == 400


# -- chat -----------------------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_the_model_searches_and_answers_with_numbered_sources(test_db, mock_auth, setup_test_models, model):
    tag = await _tag(test_db)
    await _doc(test_db, tag)
    script = model(("search", ["payment terms"]), ("text", "Claims are paid within 30 days [1]."))
    r = client.post(f"{BASE}/knowledge/chat", json={"messages": [{"role": "user", "content": "When are claims paid?"}], "scope": {"tag_ids": [tag]}}, headers=get_auth_headers())
    assert r.status_code == 200, r.text
    events = _events(r)
    assert [e.get("type") for e in events if e.get("type")] == ["tool_call", "tool_result"]
    final = events[-1]
    assert final["done"] and final["sources"][0]["n"] == 1 and final["sources"][0]["source"] == "policy.pdf"
    assert "".join(e.get("chunk", "") for e in events) == "Claims are paid within 30 days [1]."
    assert script.searched[0]["query"] == "payment terms" and script.searched[0]["team_id"] == TEST_TEAM_ID
    # The tool's answer to the model is numbered, with the document and page.
    tool_message = script.calls[1]["messages"][-1]
    assert tool_message["role"] == "tool" and tool_message["content"].startswith("[1] policy.pdf, page 2")


@pytest.mark.asyncio
async def test_what_the_model_says_before_it_searches_is_not_the_answer(test_db, mock_auth, setup_test_models, model):
    tag = await _tag(test_db)
    await _doc(test_db, tag)
    model(("search", ("Let me look.", ["terms"])), ("text", "30 days [1]."))
    r = client.post(f"{BASE}/knowledge/chat", json={"messages": [{"role": "user", "content": "q"}], "scope": {"tag_ids": [tag]}, "stream": False}, headers=get_auth_headers())
    assert r.status_code == 200 and r.json()["text"] == "30 days [1]." and len(r.json()["tool_calls"]) == 1


@pytest.mark.asyncio
async def test_a_passage_found_twice_keeps_its_number(test_db, mock_auth, setup_test_models, model):
    tag = await _tag(test_db)
    await _doc(test_db, tag)
    model(("search", ["a"]), ("search", ["b"]), ("text", "ok"))
    r = client.post(f"{BASE}/knowledge/chat", json={"messages": [{"role": "user", "content": "q"}], "scope": {"tag_ids": [tag]}, "stream": False}, headers=get_auth_headers())
    body = r.json()
    assert len(body["sources"]) == 1 and [t["sources"] for t in body["tool_results"]] == [[1], []]


@pytest.mark.asyncio
async def test_a_tool_the_model_invents_is_refused_politely(test_db, mock_auth, setup_test_models, model):
    tag = await _tag(test_db)
    await _doc(test_db, tag)
    script = model(("search", [("delete_everything", {})]), ("text", "ok"))
    r = client.post(f"{BASE}/knowledge/chat", json={"messages": [{"role": "user", "content": "q"}], "scope": {"tag_ids": [tag]}, "stream": False}, headers=get_auth_headers())
    assert r.status_code == 200 and script.calls[1]["messages"][-1]["content"] == "Unknown tool."


@pytest.mark.asyncio
async def test_the_model_cannot_search_for_ever(test_db, mock_auth, setup_test_models, model):
    tag = await _tag(test_db)
    await _doc(test_db, tag)
    script = model(*[("search", [f"q{i}"]) for i in range(MAX_ROUNDS + 3)])
    r = client.post(f"{BASE}/knowledge/chat", json={"messages": [{"role": "user", "content": "q"}], "scope": {"tag_ids": [tag]}, "stream": False}, headers=get_auth_headers())
    assert r.status_code == 200
    assert len(script.calls) == MAX_ROUNDS + 1 and script.calls[-1]["tools"] is None  # the last round must answer


@pytest.mark.asyncio
async def test_a_knowledge_base_gives_its_scope_prompt_and_model(test_db, mock_auth, setup_test_models, model):
    tag = await _tag(test_db)
    await _doc(test_db, tag)
    kb = client.post(f"{BASE}/knowledge-bases", json={"name": "K", "tag_ids": [tag], "system_prompt": "Answer like a lawyer.", "model": "gpt-4o-mini"}, headers=get_auth_headers()).json()
    script = model(("search", ["x"]), ("text", "ok"))
    r = client.post(f"{BASE}/knowledge-bases/{kb['id']}/chat", json={"messages": [{"role": "user", "content": "q"}], "stream": False}, headers=get_auth_headers())
    assert r.status_code == 200 and r.json()["model"] == "gpt-4o-mini"
    assert "Answer like a lawyer." in script.calls[0]["messages"][0]["content"]
    assert script.searched[0]["scopes"][0].tag_ids == [tag]


@pytest.mark.asyncio
async def test_the_answer_says_what_is_not_searchable_yet(test_db, mock_auth, setup_test_models, model):
    tag = await _tag(test_db)
    await _doc(test_db, tag)
    script = model(("text", "ok"))
    client.post(f"{BASE}/knowledge/chat", json={"messages": [{"role": "user", "content": "q"}], "scope": {"tag_ids": [tag]}, "stream": False}, headers=get_auth_headers())
    assert "Only 0 of 1 documents in scope can be searched yet" in script.calls[0]["messages"][0]["content"]


@pytest.mark.asyncio
async def test_chat_refuses_what_it_cannot_answer(test_db, mock_auth, setup_test_models, model):
    tag = await _tag(test_db)
    url = f"{BASE}/knowledge/chat"
    user = [{"role": "user", "content": "q"}]
    assert client.post(url, json={"messages": user}, headers=get_auth_headers()).status_code == 422  # no scope
    last = client.post(url, json={"messages": [{"role": "assistant", "content": "a"}], "scope": {"tag_ids": [tag]}}, headers=get_auth_headers())
    assert last.status_code == 400
    off = client.post(url, json={"messages": user, "scope": {"tag_ids": [tag]}, "model": "gpt-4.1-mini"}, headers=get_auth_headers())
    assert off.status_code == 400 and "not enabled" in off.json()["detail"]
    embed_model = client.post(url, json={"messages": user, "scope": {"tag_ids": [tag]}, "model": "text-embedding-3-small"}, headers=get_auth_headers())
    assert embed_model.status_code == 400


@pytest.mark.asyncio
async def test_a_failure_part_way_is_an_event(test_db, mock_auth, setup_test_models, model):
    tag = await _tag(test_db)
    await _doc(test_db, tag)
    model(("fail", "the provider went away"))
    r = client.post(f"{BASE}/knowledge/chat", json={"messages": [{"role": "user", "content": "q"}], "scope": {"tag_ids": [tag]}}, headers=get_auth_headers())
    assert r.status_code == 200 and _events(r)[-1] == {"error": "the provider went away", "done": True}


@pytest.mark.asyncio
async def test_what_the_caller_sends_back_is_the_conversation(test_db, mock_auth, setup_test_models, model):
    tag = await _tag(test_db)
    await _doc(test_db, tag)
    script = model(("text", "second answer"))
    history = [{"role": "user", "content": "first"}, {"role": "assistant", "content": "first answer"}, {"role": "user", "content": "second"}]
    client.post(f"{BASE}/knowledge/chat", json={"messages": history, "scope": {"tag_ids": [tag]}, "stream": False}, headers=get_auth_headers())
    assert [m["content"] for m in script.calls[0]["messages"][1:]] == ["first", "first answer", "second"]
    assert await test_db.chat_threads.count_documents({}) == 0  # the server keeps nothing
