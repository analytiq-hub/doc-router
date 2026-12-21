"""KnowledgeBasesAsSavedScopes: knowledge bases become saved scopes over one index per team
(docs/knowledge_base_scope_plan.md)."""

import pytest
import pytest_asyncio
from bson import ObjectId

from analytiq_data.migrations.migration import KnowledgeBasesAsSavedScopes

pytestmark = pytest.mark.ci


@pytest_asyncio.fixture
async def empty_db(test_db):
    client = test_db.client
    name = f"{test_db.name}_kbscopes"
    await client.drop_database(name)
    yield client[name]
    await client.drop_database(name)


@pytest.mark.asyncio
async def test_knowledge_bases_become_saved_scopes(empty_db):
    db = empty_db
    kb_id = ObjectId()
    tag = str(ObjectId())
    await db.knowledge_bases.insert_one({
        "_id": kb_id, "team_id": "t1", "name": "Policies", "description": "d", "system_prompt": "Be brief.",
        "tag_ids": [tag], "chunker_type": "recursive", "chunk_size": 512, "chunk_overlap": 128,
        "embedding_model": "text-embedding-3-small", "embedding_dimensions": 1536, "status": "active",
        "document_count": 3, "chunk_count": 40, "reconcile_enabled": False,
    })
    await db[f"kb_vectors_{kb_id}"].insert_one({"document_id": "d1", "embedding": [0.1]})
    await db.document_index.insert_one({"kb_id": str(kb_id), "document_id": "d1"})
    await db.embedding_cache.insert_one({"chunk_hash": "h"})
    await db.kb_reconciliation_locks.insert_one({"kb_id": str(kb_id)})
    await db.prompt_revisions.insert_one({"prompt_id": "p1", "kb_id": str(kb_id)})
    await db.chat_threads.insert_many([{"kb_id": str(kb_id), "title": "kb"}, {"document_id": "d1", "title": "agent"}])

    migration = KnowledgeBasesAsSavedScopes()
    assert await migration.up(db) is True

    kb = await db.knowledge_bases.find_one({"_id": kb_id})
    assert kb["scope"] == {"tag_ids": [tag]} and kb["name"] == "Policies" and kb["system_prompt"] == "Be brief."
    assert not {"tag_ids", "chunker_type", "embedding_model", "status", "chunk_count"} & set(kb)
    rev = await db.prompt_revisions.find_one({"prompt_id": "p1"})
    assert rev["knowledge"]["knowledge_base_id"] == str(kb_id) and "kb_id" not in rev
    names = set(await db.list_collection_names())
    assert not {f"kb_vectors_{kb_id}", "document_index", "embedding_cache", "kb_reconciliation_locks"} & names
    assert [t["title"] async for t in db.chat_threads.find()] == ["agent"]  # the document agent's stay

    assert await migration.up(db) is True  # safe to run again
    assert await migration.down(db) is True
    kb = await db.knowledge_bases.find_one({"_id": kb_id})
    assert kb["tag_ids"] == [tag] and kb["status"] == "active" and "scope" not in kb
    assert (await db.prompt_revisions.find_one({"prompt_id": "p1"}))["kb_id"] == str(kb_id)
