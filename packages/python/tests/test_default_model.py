"""Default LLM model and silent fallback (docs/aws_region_support_plan.md, phase 0)."""

from unittest.mock import AsyncMock, patch

import pytest

import analytiq_data as ad
from analytiq_data.llm import llm as llm_module
from tests.conftest_utils import TEST_TEAM_ID, client, get_auth_headers

pytestmark = pytest.mark.ci  # uv run tests ci: representative fast sample


async def _providers(db, *rows):
    """Replace the llm_providers collection with (name, enabled, [models]) rows."""
    await db.llm_providers.delete_many({})
    await db.system_settings.delete_many({})
    for name, enabled, models in rows:
        await db.llm_providers.insert_one(
            {"name": name, "enabled": enabled, "litellm_models_available": models, "litellm_models_enabled": models}
        )


@pytest.mark.asyncio
async def test_enabled_models_order_and_disabled_providers(test_db):
    await _providers(
        test_db,
        ("openai", True, ["gpt-4o", "text-embedding-3-small"]),
        ("anthropic", True, ["claude-sonnet-4-6"]),
        ("gemini", False, ["gemini/gemini-2.5-flash"]),
    )
    # Catalog order: anthropic before openai; disabled providers left out.
    assert await ad.llm.enabled_models() == ["claude-sonnet-4-6", "gpt-4o", "text-embedding-3-small"]
    # Embedding models are not chat models.
    assert await ad.llm.enabled_chat_models() == ["claude-sonnet-4-6", "gpt-4o"]


@pytest.mark.asyncio
async def test_default_model_setting_and_fallbacks(test_db):
    await _providers(test_db, ("openai", True, ["gpt-4o", "gpt-4o-mini"]))
    # No setting: the first enabled chat model.
    assert await ad.llm.default_model() == "gpt-4o"

    await ad.system.settings.update_system_settings(default_llm_model="gpt-4o-mini")
    assert await ad.llm.default_model() == "gpt-4o-mini"

    # The configured model is disabled later: back to the first enabled chat model.
    await test_db.llm_providers.update_one({"name": "openai"}, {"$set": {"litellm_models_enabled": ["gpt-4o"]}})
    assert await ad.llm.default_model() == "gpt-4o"

    # Clearing the setting.
    await ad.system.settings.update_system_settings(default_llm_model=None)
    assert await ad.system.settings.get_default_llm_model() is None


@pytest.mark.asyncio
async def test_no_enabled_model(test_db):
    await _providers(test_db, ("openai", False, ["gpt-4o"]))
    with pytest.raises(ad.llm.NoLLMModelError, match="No LLM model is enabled"):
        await ad.llm.default_model()


@pytest.mark.asyncio
async def test_resolve_model(test_db):
    await _providers(test_db, ("openai", True, ["gpt-4o", "gpt-4o-mini"]))
    await ad.system.settings.update_system_settings(default_llm_model="gpt-4o-mini")
    assert await ad.llm.resolve_model("gpt-4o") == "gpt-4o"  # enabled: kept
    assert await ad.llm.resolve_model("gpt-3.5-turbo") == "gpt-4o-mini"  # not enabled: default
    assert await ad.llm.resolve_model(None) == "gpt-4o-mini"  # no model: default
    assert await ad.llm.resolve_model("us.anthropic.claude-retired-v1:0") == "gpt-4o-mini"


@pytest.mark.parametrize(
    "message",
    [
        "litellm.NotFoundError: OpenAIException - The model `gpt-4o-mini` does not exist or you do not have access to it.",
        'litellm.BadRequestError: BedrockException - {"message":"The provided model identifier is invalid."}',
        'litellm.NotFoundError: AnthropicException - {"type":"error","error":{"type":"not_found_error","message":"model: claude-3-opus-20240229"}}',
        "litellm.NotFoundError: VertexAIException - models/gemini-1.0-pro is not found for API version v1beta",
        "litellm.BadRequestError: The model `llama3-70b-8192` has been decommissioned and is no longer supported.",
        "ValidationException: This model version has reached the end of its life.",
    ],
)
def test_model_gone_errors(message):
    assert ad.llm.is_model_gone_error(Exception(message))


@pytest.mark.parametrize(
    "message",
    [
        "litellm.AuthenticationError: OpenAIException - Incorrect API key provided: sk-xxx.",
        "litellm.RateLimitError: You exceeded your current quota. model: gpt-4o",
        "AccessDeniedException: You don't have access to the model with the specified model ID.",
        "litellm.BadRequestError: Invocation of model ID anthropic.claude-sonnet-4-6 with on-demand throughput isn't supported.",
        "litellm.ContentPolicyViolationError: content filter triggered for model gpt-4o",
        "litellm.Timeout: Request timed out",
        "Document not found",
    ],
)
def test_other_errors_are_not_model_gone(message):
    assert not ad.llm.is_model_gone_error(Exception(message))


@pytest.mark.asyncio
async def test_run_llm_retries_once_on_default_model(test_db):
    await _providers(test_db, ("openai", True, ["gpt-4o", "gpt-4o-mini"]))
    await ad.system.settings.update_system_settings(default_llm_model="gpt-4o-mini")
    gone = Exception("litellm.NotFoundError: The model `gpt-4o` does not exist")
    once = AsyncMock(side_effect=[gone, {"ok": True}])
    with patch.object(llm_module, "_run_llm_once", once):
        result = await ad.llm.run_llm(None, "doc1", "rev1", llm_model="gpt-4o")
    assert result == {"ok": True}
    assert once.await_count == 2
    retry_args = once.await_args_list[1].args
    assert retry_args[3] == "gpt-4o-mini" and retry_args[4] is True  # default model, force


@pytest.mark.asyncio
async def test_run_llm_does_not_retry_other_errors_or_the_default_itself(test_db):
    await _providers(test_db, ("openai", True, ["gpt-4o", "gpt-4o-mini"]))
    await ad.system.settings.update_system_settings(default_llm_model="gpt-4o-mini")

    quota = AsyncMock(side_effect=Exception("litellm.RateLimitError: quota exceeded"))
    with patch.object(llm_module, "_run_llm_once", quota), pytest.raises(Exception, match="quota"):
        await ad.llm.run_llm(None, "doc1", "rev1", llm_model="gpt-4o")
    assert quota.await_count == 1

    gone = AsyncMock(side_effect=Exception("The model `gpt-4o-mini` does not exist"))
    with patch.object(llm_module, "_run_llm_once", gone), pytest.raises(Exception, match="does not exist"):
        await ad.llm.run_llm(None, "doc1", "rev1", llm_model="gpt-4o-mini")  # already the default
    assert gone.await_count == 1


@pytest.mark.asyncio
async def test_system_settings_default_model_api(test_db, mock_auth):
    await _providers(test_db, ("openai", True, ["gpt-4o", "gpt-3.5-turbo-instruct", "text-embedding-3-small"]))
    url = "/v0/account/system_settings"

    r = client.get(url, headers=get_auth_headers())
    assert r.status_code == 200, r.text
    assert r.json()["default_llm_model"] is None
    assert r.json()["effective_default_llm_model"] == "gpt-4o"
    assert "gpt-4o" in r.json()["default_llm_model_choices"]
    assert "text-embedding-3-small" not in r.json()["default_llm_model_choices"]

    r = client.patch(url, json={"default_llm_model": "claude-sonnet-4-6"}, headers=get_auth_headers())
    assert r.status_code == 400 and "not an enabled chat model" in r.text

    r = client.patch(url, json={"default_llm_model": "text-embedding-3-small"}, headers=get_auth_headers())
    assert r.status_code == 400

    with patch("analytiq_data.llm.default_model.litellm.supports_response_schema", return_value=False):
        r = client.patch(url, json={"default_llm_model": "gpt-4o"}, headers=get_auth_headers())
    assert r.status_code == 400 and "structured output" in r.text

    r = client.patch(url, json={"default_llm_model": "gpt-4o"}, headers=get_auth_headers())
    assert r.status_code == 200, r.text
    assert r.json()["default_llm_model"] == "gpt-4o"

    r = client.patch(url, json={"default_llm_model": None}, headers=get_auth_headers())
    assert r.status_code == 200 and r.json()["default_llm_model"] is None


def test_can_be_default_needs_structured_output_and_pdf_input():
    assert ad.llm.can_be_default("claude-haiku-5-5")
    assert ad.llm.can_be_default("gemini/gemini-3.8-flash")
    assert not ad.llm.can_be_default("mistral/mistral-tiny")  # text only
    assert not ad.llm.can_be_default("xai/grok-4-1-fast-reasoning")  # text only
    assert not ad.llm.can_be_default("no-such-model")


@pytest.mark.asyncio
async def test_text_only_model_cannot_be_default(test_db, mock_auth):
    # The automatic default skips the text-only model.
    await _providers(test_db, ("mistral", True, ["mistral/mistral-tiny"]), ("gemini", True, ["gemini/gemini-3.8-flash"]))
    assert await ad.llm.default_model() == "gemini/gemini-3.8-flash"

    url = "/v0/account/system_settings"
    r = client.get(url, headers=get_auth_headers())
    assert r.json()["default_llm_model_choices"] == ["gemini/gemini-3.8-flash"]
    r = client.patch(url, json={"default_llm_model": "mistral/mistral-tiny"}, headers=get_auth_headers())
    assert r.status_code == 400 and "PDF input" in r.text

    # Only a text-only model enabled: still used, so runs do not fail.
    await _providers(test_db, ("mistral", True, ["mistral/mistral-tiny"]))
    assert await ad.llm.default_model() == "mistral/mistral-tiny"


@pytest.mark.asyncio
async def test_prompt_without_model_gets_default(test_db, mock_auth):
    await _providers(test_db, ("openai", True, ["gpt-4o", "gpt-4o-mini"]))
    await ad.system.settings.update_system_settings(default_llm_model="gpt-4o")
    r = client.post(
        f"/v0/teams/{TEST_TEAM_ID}/prompts",
        json={"name": "No model given", "content": "Extract the fields."},
        headers=get_auth_headers(),
    )
    assert r.status_code == 200, r.text
    assert r.json()["model"] == "gpt-4o"

    await _providers(test_db, ("openai", False, ["gpt-4o"]))
    r = client.post(
        f"/v0/teams/{TEST_TEAM_ID}/prompts",
        json={"name": "Nothing enabled", "content": "Extract the fields."},
        headers=get_auth_headers(),
    )
    assert r.status_code == 400 and "No LLM model is enabled" in r.text


@pytest.mark.asyncio
async def test_team_models_endpoint_returns_default_model(test_db, mock_auth):
    await _providers(test_db, ("openai", True, ["gpt-4o", "gpt-4o-mini"]))
    await ad.system.settings.update_system_settings(default_llm_model="gpt-4o-mini")
    r = client.get(f"/v0/teams/{TEST_TEAM_ID}/llm/models", headers=get_auth_headers())
    assert r.status_code == 200, r.text
    assert r.json()["default_model"] == "gpt-4o-mini"
    assert set(r.json()["models"]) == {"gpt-4o", "gpt-4o-mini"}

    await _providers(test_db, ("openai", False, ["gpt-4o"]))
    r = client.get(f"/v0/teams/{TEST_TEAM_ID}/llm/models", headers=get_auth_headers())
    assert r.status_code == 200 and r.json()["default_model"] is None
