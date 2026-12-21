"""The knowledge base's foundations: the team's settings, the embedding call, a document's page count
(delta's ``tests/test_kb_foundations.py``, on doc-router: docs/knowledge_base_scope_plan.md).

LiteLLM is not called: ``ad.llm.aembedding`` is replaced by a fake that records its arguments."""

from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

import analytiq_data as ad
from analytiq_data.kb import (
    DEFAULT_EMBEDDING_MODEL,
    EMBEDDING_MODELS,
    EmbeddingError,
    KbConfig,
    apply_kb_config_update,
    embed,
    kb_catalog,
    merge_kb_config,
)
from analytiq_data.kb import embeddings as embeddings_module
from analytiq_data.kb.models import COHERE_V4, OPENAI_LARGE, OPENAI_SMALL, TITAN_V2
from tests.conftest_utils import client, get_token_headers

pytestmark = pytest.mark.ci


# -- the settings ---------------------------------------------------------------------------------


def test_the_defaults_are_the_plans():
    cfg = KbConfig()
    assert cfg.embedding_model == "amazon.titan-embed-text-v2:0" == DEFAULT_EMBEDDING_MODEL
    assert cfg.chunking.effective() == ("recursive", 512, 128)
    assert (cfg.kept_tag_page_limit, cfg.kept_total_page_limit, cfg.scope_page_limit) == (5_000, 50_000, 5_000)
    assert (cfg.auto_ocr_pages, cfg.eviction_days, cfg.coalesce_neighbors) == (200, 30, 1)
    assert set(EMBEDDING_MODELS) == {OPENAI_SMALL.id, OPENAI_LARGE.id, TITAN_V2.id, COHERE_V4.id}
    assert (TITAN_V2.width, COHERE_V4.width, OPENAI_SMALL.width) == (1024, 1536, 1536)
    assert (TITAN_V2.asymmetric, COHERE_V4.asymmetric) == (False, True)


def test_chunking_presets_and_custom_settings():
    sizes = {p["name"]: (p["chunk_size"], p["chunk_overlap"]) for p in kb_catalog()["chunking_presets"]}
    assert sizes == {"standard": (512, 128), "short": (256, 64), "long": (1024, 200)}
    for name, (size, overlap) in sizes.items():
        cfg = KbConfig.model_validate({"chunking": {"preset": name}})
        assert cfg.chunking.effective() == ("recursive", size, overlap)
    custom = KbConfig.model_validate(
        {"chunking": {"preset": "custom", "chunker_type": "sentence", "chunk_size": 300, "chunk_overlap": 30}}
    )
    assert custom.chunking.effective() == ("sentence", 300, 30)
    # The custom values are kept while a preset is chosen, and ignored.
    kept = KbConfig.model_validate({"chunking": {"preset": "short", "chunk_size": 300}})
    assert kept.chunking.effective() == ("recursive", 256, 64)


@pytest.mark.parametrize(
    "bad",
    [
        {"embedding_model": "gpt-4o"},  # not in the catalog
        {"chunking": {"chunk_size": 49}},
        {"chunking": {"chunk_size": 2001}},
        {"chunking": {"chunk_size": 100, "chunk_overlap": 100}},
        {"chunking": {"chunker_type": "semantic"}},  # disabled, as before
        {"chunking": {"preset": "huge"}},
        {"chunking": {"preprocess": {"strip_patterns": ["("]}}},
        {"kept_tag_page_limit": 0},
        {"kept_tag_page_limit": 60_000},  # more than the total
        {"scope_page_limit": 100_001},
        {"auto_ocr_pages": -1},
        {"eviction_days": 0},
        {"coalesce_neighbors": 6},
    ],
)
def test_invalid_settings_are_refused(bad):
    with pytest.raises(ValueError):
        apply_kb_config_update(None, bad)


def test_a_partial_update_merges_over_what_is_stored():
    stored = apply_kb_config_update(None, {"scope_page_limit": 800, "chunking": {"preset": "long"}})
    again = apply_kb_config_update(stored, {"chunking": {"preprocess": {"strip_page_numbers": True}}})
    cfg = merge_kb_config(again)
    assert cfg.scope_page_limit == 800 and cfg.chunking.preset == "long"
    assert cfg.chunking.preprocess.strip_page_numbers and cfg.chunking.preprocess.heading_split_depth == 3
    # Stored garbage falls back to the defaults rather than breaking the page.
    assert merge_kb_config({"embedding_model": "nope"}) == KbConfig()
    assert merge_kb_config(None) == KbConfig()


@pytest.mark.asyncio
async def test_the_team_api_has_the_settings(test_db, team_and_users):
    team_id = team_and_users["team_id"]
    admin = get_token_headers(team_and_users["admin"]["session_token"])
    url = f"/v0/account/teams/{team_id}"
    team = client.get(f"/v0/account/teams?team_id={team_id}", headers=admin).json()["teams"][0]
    assert team["kb_config"]["embedding_model"] == DEFAULT_EMBEDDING_MODEL
    assert [m["id"] for m in team["kb_catalog"]["embedding_models"]] == list(EMBEDDING_MODELS)

    r = client.put(url, json={"kb_config": {"embedding_model": COHERE_V4.id, "eviction_days": 7}}, headers=admin)
    assert r.status_code == 200, r.text
    assert r.json()["kb_config"]["embedding_model"] == COHERE_V4.id and r.json()["kb_config"]["eviction_days"] == 7
    # A later partial update keeps the rest.
    cfg = client.put(url, json={"kb_config": {"scope_page_limit": 1000}}, headers=admin).json()["kb_config"]
    assert (cfg["embedding_model"], cfg["eviction_days"], cfg["scope_page_limit"]) == (COHERE_V4.id, 7, 1000)

    bad = client.put(url, json={"kb_config": {"chunking": {"chunk_size": 10}}}, headers=admin)
    assert bad.status_code == 400 and "kb_config" in bad.json()["detail"]
    assert client.put(url, json={"kb_config": {"embedding_model": "gpt"}}, headers=admin).status_code == 400
    # Kept tags have their own route (it asks before it starts OCR).
    kept = client.put(url, json={"kb_config": {"kept_tags": []}}, headers=admin)
    assert kept.status_code == 400 and "kept-tags" in kept.json()["detail"]


@pytest.mark.asyncio
async def test_a_member_who_is_not_an_admin_cannot_change_the_settings(test_db, team_and_users):
    member = get_token_headers(team_and_users["member"]["session_token"])
    r = client.put(f"/v0/account/teams/{team_and_users['team_id']}", json={"kb_config": {"eviction_days": 3}}, headers=member)
    assert r.status_code == 403


# -- the embedding call ---------------------------------------------------------------------------


@pytest.fixture
def embedding_calls(monkeypatch):
    """``ad.llm.aembedding`` replaced: records the calls; answers vectors of the model's width, in
    reverse order (``embed`` puts them back). SPUs are not checked or recorded."""
    made = []

    async def fake(analytiq_client, model, texts, **extra):
        made.append({"model": model, "input": texts, **extra})
        width = EMBEDDING_MODELS[model].width
        data = [{"index": i, "embedding": [float(i)] * width} for i in reversed(range(len(texts)))]
        return SimpleNamespace(data=data, usage=SimpleNamespace(total_tokens=3 * len(texts)))

    monkeypatch.setattr(ad.llm, "aembedding", fake)
    monkeypatch.setattr(ad.payments, "check_spu_limits", AsyncMock(return_value=True))
    monkeypatch.setattr(ad.payments, "record_spu_usage", AsyncMock(return_value=None))
    return made


@pytest.mark.asyncio
async def test_documents_and_queries_are_embedded_differently_by_cohere(embedding_calls):
    doc = await embed(None, "team", COHERE_V4.id, ["a", "b"], kind="document")
    query = await embed(None, "team", COHERE_V4.id, ["a"], kind="query")
    assert [c["input_type"] for c in embedding_calls] == ["search_document", "search_query"]
    assert doc.tokens == 6 and len(doc.vectors) == 2 and len(doc.vectors[0]) == 1536
    # The answer is put back in the order of the texts.
    assert [v[0] for v in doc.vectors] == [0.0, 1.0] and len(query.vectors) == 1


@pytest.mark.asyncio
async def test_a_symmetric_model_takes_no_input_type(embedding_calls):
    result = await embed(None, "team", TITAN_V2.id, ["x"], kind="document")
    assert "input_type" not in embedding_calls[0] and len(result.vectors[0]) == 1024


@pytest.mark.asyncio
async def test_texts_go_in_batches(embedding_calls):
    result = await embed(None, "team", OPENAI_SMALL.id, [str(i) for i in range(200)], kind="document")
    assert [len(c["input"]) for c in embedding_calls] == [96, 96, 8]
    assert len(result.vectors) == 200 and result.tokens == 600


@pytest.mark.asyncio
async def test_embeddings_are_metered_in_spus(embedding_calls):
    await embed(None, "team", OPENAI_SMALL.id, [str(i) for i in range(300)], kind="document")
    await embed(None, "team", OPENAI_SMALL.id, ["q"], kind="query")
    charged = [c.kwargs["spus"] for c in ad.payments.record_spu_usage.await_args_list]
    assert charged == [2, 1]  # one SPU per 250 passages, one per query


@pytest.mark.asyncio
async def test_a_wrong_width_is_refused(monkeypatch, embedding_calls):
    async def short(analytiq_client, model, texts, **extra):
        return SimpleNamespace(data=[{"index": 0, "embedding": [0.0] * 10}], usage=SimpleNamespace(total_tokens=1))

    monkeypatch.setattr(ad.llm, "aembedding", short)
    with pytest.raises(EmbeddingError, match="width 10, not 1024"):
        await embed(None, "team", TITAN_V2.id, ["x"], kind="document")


@pytest.mark.asyncio
async def test_a_throttle_is_retried_and_a_bad_request_is_not(monkeypatch, embedding_calls):
    import litellm

    monkeypatch.setattr(embeddings_module, "RETRY_BASE_SECS", 0)
    attempts = []

    async def flaky(analytiq_client, model, texts, **extra):
        attempts.append(1)
        if len(attempts) < 3:
            raise litellm.RateLimitError("slow down", "bedrock", model)
        return SimpleNamespace(data=[{"index": 0, "embedding": [0.0] * 1024}], usage=SimpleNamespace(total_tokens=1))

    monkeypatch.setattr(ad.llm, "aembedding", flaky)
    assert len((await embed(None, "team", TITAN_V2.id, ["x"], kind="query")).vectors) == 1
    assert len(attempts) == 3

    async def refused(analytiq_client, model, texts, **extra):
        raise litellm.BadRequestError("too long", model, "bedrock")

    monkeypatch.setattr(ad.llm, "aembedding", refused)
    with pytest.raises(EmbeddingError, match="refused"):
        await embed(None, "team", TITAN_V2.id, ["x"], kind="query")


@pytest.mark.asyncio
async def test_a_model_outside_the_catalog_is_refused(embedding_calls):
    with pytest.raises(EmbeddingError, match="not an embedding model"):
        await embed(None, "team", "gpt-4o", ["x"], kind="query")


# -- page counts ----------------------------------------------------------------------------------


def _pdf(pages: int) -> bytes:
    import fitz

    pdf = fitz.open()
    for i in range(pages):
        pdf.new_page().insert_text((72, 72), f"Page {i + 1}")
    return pdf.tobytes()


def test_count_pdf_pages_says_when_it_cannot_count():
    assert ad.common.doc.count_pdf_pages(_pdf(3)) == 3
    assert ad.common.doc.count_pdf_pages(b"not a pdf") is None


@pytest.mark.asyncio
async def test_an_upload_records_its_pages(test_db, mock_auth):
    import base64

    from tests.conftest_utils import TEST_TEAM_ID, get_auth_headers

    r = client.post(
        f"/v0/teams/{TEST_TEAM_ID}/documents",
        json={"documents": [{"name": "three.pdf", "content": base64.b64encode(_pdf(3)).decode()}]},
        headers=get_auth_headers(),
    )
    assert r.status_code == 200, r.text
    doc_id = r.json()["documents"][0]["document_id"]
    from bson import ObjectId

    doc = await test_db.docs.find_one({"_id": ObjectId(doc_id)})
    assert (doc["page_count"], doc["pages_counted"]) == (3, True)
