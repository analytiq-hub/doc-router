"""Newer LLM versions: Claude 5.x (Anthropic direct and Bedrock), OpenAI GPT-6.2, Gemini 4 / 3.8
(Gemini API and Vertex AI). Each is configured, survives the startup check against LiteLLM's model
lists, routes to the right provider and has pricing; Claude 5.x is called without the parameters it
refuses (``temperature`` and fixed thinking budgets)."""

import os
from unittest.mock import AsyncMock, patch

import litellm
import pytest

import analytiq_data as ad
from analytiq_data.llm.llm import (
    _litellm_acompletion_with_retry,
    openai_rejects_custom_temperature,
    claude_rejects_sampling_params,
    claude_uses_adaptive_thinking,
    reasoning_thinking_param,
    sampling_params,
)

pytestmark = pytest.mark.ci  # uv run tests ci: representative fast sample

assert os.environ["ENV"] == "pytest"

NEW_ANTHROPIC = ["claude-haiku-5-5", "claude-sonnet-5-5", "claude-opus-5-5", "claude-fable-5-2"]
NEW_BEDROCK = [f"anthropic.{m}" for m in NEW_ANTHROPIC]  # catalog names: no region prefix


@pytest.mark.parametrize("provider,models", [("anthropic", NEW_ANTHROPIC), ("bedrock", NEW_BEDROCK)])
def test_new_claude_models_are_available_enabled_and_known_to_litellm(provider, models):
    config = ad.llm.get_llm_providers()[provider]
    known = set(litellm.models_by_provider[config["litellm_provider"]])
    for model in models:
        assert model in config["litellm_models_available"]
        assert model in config["litellm_models_enabled"]
        assert model in known, f"{model} would be dropped at startup: LiteLLM does not list it"


@pytest.mark.parametrize(
    "model,rejects,adaptive",
    [
        ("claude-opus-5-5", True, True),
        ("claude-sonnet-5-5", True, True),
        ("claude-haiku-5-5", True, True),
        ("claude-fable-5-2", True, True),
        ("us.anthropic.claude-opus-5-5", True, True),
        ("us.anthropic.claude-fable-5-2", True, True),
        ("claude-opus-4-8", True, True),
        ("claude-opus-4-7", True, True),
        ("claude-opus-4-6", False, True),
        ("us.anthropic.claude-sonnet-4-6", False, True),
        ("us.anthropic.claude-opus-4-6-v1", False, True),
        ("claude-sonnet-4-5-20250929", False, False),
        ("claude-sonnet-4-20250514", False, False),  # the date is not a minor version
        ("claude-opus-4-1-20250805", False, False),
        ("us.anthropic.claude-haiku-4-5-20251001-v1:0", False, False),
        ("gpt-5.2", False, False),
        ("gemini/gemini-3.5-flash", False, False),
    ],
)
def test_claude_version_rules(model, rejects, adaptive):
    assert claude_rejects_sampling_params(model) is rejects
    assert claude_uses_adaptive_thinking(model) is adaptive
    expected_thinking = {"type": "adaptive"} if adaptive else {"type": "enabled", "budget_tokens": 4096}
    assert reasoning_thinking_param(model) == expected_thinking


def test_sampling_params():
    assert sampling_params("claude-opus-5-5") == {}
    assert sampling_params("claude-opus-5-5", thinking={"type": "adaptive"}) == {}
    assert sampling_params("claude-sonnet-4-6") == {"temperature": 0.1}
    assert sampling_params("claude-sonnet-4-6", thinking={"type": "adaptive"}) == {"temperature": 1.0}
    assert sampling_params("gemini/gemini-3.5-flash") == {"temperature": 1.0}


async def _call(model: str, **kw) -> dict:
    with patch("analytiq_data.llm.llm.litellm.acompletion", new_callable=AsyncMock) as acompletion, patch(
        "analytiq_data.llm.llm.add_aws_params", new_callable=AsyncMock, create=True
    ), patch("analytiq_data.llm.llm_aws.add_aws_params", new_callable=AsyncMock):
        acompletion.return_value = object()
        await _litellm_acompletion_with_retry(
            None, model=model, messages=[{"role": "user", "content": "hi"}], api_key="k", **kw
        )
    return acompletion.call_args.kwargs


@pytest.mark.asyncio
@pytest.mark.parametrize("model", NEW_ANTHROPIC + NEW_BEDROCK)
async def test_new_models_are_called_without_temperature(test_db, model):
    params = await _call(model, thinking=reasoning_thinking_param(model))
    assert "temperature" not in params
    assert params["thinking"] == {"type": "adaptive"}


@pytest.mark.asyncio
async def test_older_claude_keeps_temperature_and_budget(test_db):
    params = await _call("claude-sonnet-4-20250514", thinking=reasoning_thinking_param("claude-sonnet-4-20250514"))
    assert params["temperature"] == 1.0  # thinking on: Anthropic requires temperature 1
    assert params["thinking"] == {"type": "enabled", "budget_tokens": 4096}
    params = await _call("claude-sonnet-4-20250514")
    assert params["temperature"] == 0.1


# --- OpenAI GPT-6.2 and Gemini 4 / 3.8 (Gemini API and Vertex AI) --------------------------------

NEW_OTHER = {
    "openai": (["gpt-6.2-sol", "gpt-6.2-astra"], "openai"),
    "gemini": (["gemini/gemini-3.8-flash", "gemini/gemini-4-neon", "gemini/gemini-4-carbon"], "gemini"),
    "vertex_ai": (["vertex_ai/gemini-3.8-flash", "vertex_ai/gemini-4-neon", "vertex_ai/gemini-4-carbon"], "vertex_ai"),
}


@pytest.mark.parametrize("provider", list(NEW_OTHER))
def test_new_models_configured_survive_startup_and_route(provider):
    models, expected_provider = NEW_OTHER[provider]
    config = ad.llm.get_llm_providers()[provider]
    known = set(litellm.models_by_provider[config["litellm_provider"]])
    for model in models:
        for key in ("litellm_models_available", "litellm_models_enabled", "litellm_models_chat_agent", "litellm_models_ocr"):
            assert model in config[key], (model, key)
        assert model in known, f"{model} would be dropped at startup"
        assert ad.llm.get_llm_model_provider(model) == expected_provider
        assert litellm.get_llm_provider(model)[1] == expected_provider
        assert litellm.model_cost[model]["input_cost_per_token"] > 0  # SPU pricing available


def test_vertex_patch_keeps_litellm_pricing():
    """The startup patch only registers the name; LiteLLM's own price entry is kept."""
    entry = litellm.model_cost["vertex_ai/gemini-4-carbon"]
    assert entry.get("max_input_tokens") and entry["output_cost_per_token"] > 0


@pytest.mark.parametrize(
    "model,rejects",
    [
        ("gpt-6.2-astra", True),
        ("gpt-6.2-sol", True),
        ("gpt-6-luna", True),
        ("azure/us/gpt-6.2-astra", True),
        ("openrouter/openai/gpt-6.2-sol", True),
        ("us.openai.gpt-6.2-astra", True),
        ("gpt-5.2", False),
        ("gpt-5.1", False),
        ("gpt-4o-mini", False),
        ("openrouter/openai/gpt-5.2-chat", False),
        ("groq/openai/gpt-oss-120b", False),
        ("claude-opus-5-5", False),
    ],
)
def test_openai_gpt6_temperature_rule(model, rejects):
    assert openai_rejects_custom_temperature(model) is rejects


@pytest.mark.asyncio
@pytest.mark.parametrize("model", ["gpt-6.2-astra", "gpt-6.2-sol"])
async def test_gpt6_called_without_temperature(test_db, model):
    """Live error before the fix: "'temperature' does not support 0.1 with this model. Only the
    default (1) value is supported." """
    params = await _call(model)
    assert "temperature" not in params


@pytest.mark.asyncio
async def test_gpt5_keeps_temperature(test_db):
    params = await _call("gpt-5.2")
    assert params["temperature"] == 0.1
