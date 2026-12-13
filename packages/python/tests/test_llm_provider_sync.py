"""The provider sync at startup (setup_llm_providers) keeps the models the admin enabled in System > LLM."""

import pytest

import analytiq_data as ad
from analytiq_data.llm.providers import DEFAULTS_APPLIED_KEY

pytestmark = pytest.mark.ci

CODE = ad.llm.get_llm_providers()["bedrock"]
DEFAULTS = list(CODE["litellm_models_enabled"])
OFF_BY_DEFAULT = "openai.gpt-oss-120b-1:0"  # available, not enabled by default
ON_BY_DEFAULT = "anthropic.claude-sonnet-4-6"


async def sync():
    await ad.llm.providers.setup_llm_providers(ad.common.get_analytiq_client())


async def enabled(test_db) -> list[str]:
    return (await test_db.llm_providers.find_one({"name": "bedrock"}))["litellm_models_enabled"]


async def set_enabled(test_db, models: list[str]) -> None:
    """What System > LLM does when the admin changes the enabled models."""
    await test_db.llm_providers.update_one({"name": "bedrock"}, {"$set": {"litellm_models_enabled": models}})


@pytest.mark.asyncio
async def test_new_install_gets_the_defaults(test_db):
    await test_db.llm_providers.delete_many({})
    await sync()
    doc = await test_db.llm_providers.find_one({"name": "bedrock"})
    assert set(doc["litellm_models_enabled"]) == set(DEFAULTS)
    assert set(doc[DEFAULTS_APPLIED_KEY]) == set(DEFAULTS)


@pytest.mark.asyncio
async def test_disabled_and_enabled_models_survive_a_restart(test_db):
    await test_db.llm_providers.delete_many({})
    await sync()
    choice = [m for m in DEFAULTS if m != ON_BY_DEFAULT] + [OFF_BY_DEFAULT]
    await set_enabled(test_db, choice)
    await sync()
    await sync()
    assert set(await enabled(test_db)) == set(choice)


@pytest.mark.asyncio
async def test_a_new_default_model_is_enabled_once(test_db):
    await test_db.llm_providers.delete_many({})
    await sync()
    # As if ON_BY_DEFAULT had just been added to the code's default enabled list.
    await test_db.llm_providers.update_one(
        {"name": "bedrock"},
        {"$set": {"litellm_models_enabled": [m for m in DEFAULTS if m != ON_BY_DEFAULT],
                  DEFAULTS_APPLIED_KEY: [m for m in DEFAULTS if m != ON_BY_DEFAULT]}},
    )
    await sync()
    assert ON_BY_DEFAULT in await enabled(test_db)

    # The admin disables it: it stays disabled.
    await set_enabled(test_db, [m for m in await enabled(test_db) if m != ON_BY_DEFAULT])
    await sync()
    assert ON_BY_DEFAULT not in await enabled(test_db)


@pytest.mark.asyncio
async def test_install_from_before_keeps_its_list(test_db):
    """No record of applied defaults (installs from before the fix): the list is kept as it is."""
    await test_db.llm_providers.delete_many({})
    await sync()
    choice = [m for m in DEFAULTS if m != ON_BY_DEFAULT]
    await test_db.llm_providers.update_one(
        {"name": "bedrock"}, {"$set": {"litellm_models_enabled": choice}, "$unset": {DEFAULTS_APPLIED_KEY: ""}}
    )
    await sync()
    doc = await test_db.llm_providers.find_one({"name": "bedrock"})
    assert set(doc["litellm_models_enabled"]) == set(choice)
    assert set(doc[DEFAULTS_APPLIED_KEY]) == set(DEFAULTS)


@pytest.mark.asyncio
async def test_models_that_left_the_catalog_are_removed_and_old_names_mapped(test_db):
    await test_db.llm_providers.delete_many({})
    await sync()
    await set_enabled(test_db, ["us.anthropic.claude-sonnet-4-6", "anthropic.claude-retired-1", OFF_BY_DEFAULT])
    await sync()
    assert set(await enabled(test_db)) == {ON_BY_DEFAULT, OFF_BY_DEFAULT}
