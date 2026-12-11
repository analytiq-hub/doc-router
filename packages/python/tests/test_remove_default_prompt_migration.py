"""RemoveDefaultPrompt deletes the default prompt's stored results and the organizations' flag."""

import pytest
from bson import ObjectId

from analytiq_data.migrations.migration import RemoveDefaultPrompt

pytestmark = pytest.mark.ci  # make tests-ci: representative fast sample


@pytest.mark.asyncio
async def test_remove_default_prompt(test_db):
    doc_id = str(ObjectId())
    kept_revid = str(ObjectId())
    await test_db.llm_runs.insert_many([
        {"document_id": doc_id, "prompt_revid": "default", "llm_result": {"summary": "x"}},
        {"document_id": doc_id, "prompt_revid": kept_revid, "llm_result": {"a": 1}},
    ])
    org = (await test_db.organizations.insert_one({"name": "o", "members": [], "default_prompt_enabled": True})).inserted_id

    assert await RemoveDefaultPrompt().up(test_db) is True

    revids = [r["prompt_revid"] async for r in test_db.llm_runs.find({"document_id": doc_id})]
    assert revids == [kept_revid]
    assert "default_prompt_enabled" not in await test_db.organizations.find_one({"_id": org})
    assert await RemoveDefaultPrompt().up(test_db) is True  # safe to run again
