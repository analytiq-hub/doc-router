"""The default LLM model, and the silent fallback to it (docs/aws_region_support_plan.md, phase 0).

- ``default_model()``: the "Default model" system setting (System > LLM) when it is still an enabled chat
  model; otherwise the first enabled chat model in catalog order. ``NoLLMModelError`` when none is enabled.
- ``resolve_model(prompt_model)``: the prompt's model when it is usable (an enabled model of an enabled
  provider), otherwise the default model. Each fallback is logged; nothing is stored.
- ``organization_id`` (all functions): the organization the model is for. Ignored today (models and the
  default are deployment-wide); in place so per-organization models can be added in these functions only.
- ``is_model_gone_error(exc)``: the vendor says the model no longer exists (retired, invalid identifier).
  Callers retry such runs once on the default model; other errors (credentials, quota, throttling,
  content) are never retried on another model.
"""

from __future__ import annotations

import logging
import re

import litellm

import analytiq_data as ad

logger = logging.getLogger(__name__)

__all__ = [
    "NoLLMModelError",
    "can_be_default",
    "default_model",
    "enabled_chat_models",
    "enabled_models",
    "is_model_gone_error",
    "resolve_model",
]


class NoLLMModelError(Exception):
    """No chat model is enabled, so there is no default model."""

    def __init__(self) -> None:
        super().__init__("No LLM model is enabled. Enable one under System > LLM.")


async def enabled_models(organization_id: str | None = None) -> list[str]:
    """Enabled models of enabled providers, in catalog order (providers, then models)."""
    db = ad.common.get_async_db()
    rows = await db.llm_providers.find(
        {"enabled": True}, {"name": 1, "litellm_models_enabled": 1}
    ).to_list(length=None)
    order = {name: i for i, name in enumerate(ad.llm.get_llm_providers())}
    rows.sort(key=lambda r: order.get(r.get("name"), len(order)))
    models: list[str] = []
    for row in rows:
        for model in row.get("litellm_models_enabled") or []:
            if model not in models:
                models.append(model)
    return models


async def enabled_chat_models(organization_id: str | None = None) -> list[str]:
    return [m for m in await enabled_models(organization_id) if _is_chat(m)]


def _is_chat(model: str) -> bool:
    return not ad.llm.is_embedding_model(model) and ad.llm.is_chat_model(model)


def can_be_default(model: str) -> bool:
    """A default model must support structured output (prompts with a schema) and read PDFs (not text only)."""
    try:
        return bool(litellm.supports_response_schema(model=model)) and bool(litellm.supports_pdf_input(model=model))
    except Exception:
        return False


async def default_model(organization_id: str | None = None) -> str:
    """The configured default model if still an enabled chat model, else the first enabled chat model that
    can be a default (``can_be_default``); a text-only model only when no other chat model is enabled."""
    chat_models = await enabled_chat_models(organization_id)
    configured = ad.llm.canonical_model(await ad.system.settings.get_default_llm_model())
    if configured and configured in chat_models:
        return configured
    if configured:
        logger.warning(f"Default model {configured} is not an enabled chat model; using the first enabled one")
    if not chat_models:
        raise NoLLMModelError()
    eligible = [m for m in chat_models if can_be_default(m)]
    if not eligible:
        logger.warning(f"No enabled chat model supports structured output and PDF input; using {chat_models[0]}")
    return (eligible or chat_models)[0]


async def resolve_model(
    prompt_model: str | None, *, organization_id: str | None = None, context: str = ""
) -> str:
    """The prompt's model if it is an enabled model, otherwise the default model (logged).
    Old Bedrock names with a region prefix resolve to the catalog name."""
    prompt_model = ad.llm.canonical_model(prompt_model)
    if prompt_model and prompt_model in await enabled_models(organization_id):
        return prompt_model
    default = await default_model(organization_id)
    reason = "no model set" if not prompt_model else "not enabled"
    logger.info(f"{context + ': ' if context else ''}model {prompt_model!r} {reason}; using default model {default}")
    return default


# Vendor errors that mean the model itself is gone. Matched on the message, as LiteLLM wraps each
# vendor's error in its own exception types (NotFoundError, BadRequestError, ...).
_MODEL_GONE_PATTERNS = [
    re.compile(p, re.IGNORECASE)
    for p in (
        # "The model `gpt-4o-mini` does not exist", "models/gemini-1.0-pro is not found for API version"
        r"\bmodels?\b[^\n]{0,100}?\b(does not exist|not found|was not found|is not found|no longer (available|supported))",
        r"(does not exist|not found)[^\n]{0,60}?\bmodel\b",
        r"not_found_error[^\n]{0,120}?\bmodel\b",  # Anthropic
        r"provided model identifier is invalid",  # Bedrock
        r"invalid model (identifier|id|name)",
        r"\bmodels?\b[^\n]{0,100}?\b(has been |was |is )?(deprecated|decommissioned|retired|discontinued|end[- ]of[- ]life|reached (the |its )?end)",
        r"model_not_found",
        r"unknown model",
    )
]

# Never treated as "model gone", even if the message also mentions a model.
_NOT_MODEL_GONE_PATTERNS = [
    re.compile(p, re.IGNORECASE)
    for p in (
        r"api[ _-]?key",
        r"unauthori[sz]ed|authentication|forbidden|access ?denied|not authorized",
        r"rate limit|throttl|quota|too many requests|insufficient",
        r"content (policy|filter)|safety",
    )
]


def is_model_gone_error(exc: BaseException) -> bool:
    """True when the vendor reports that the requested model does not exist or was retired."""
    text = f"{type(exc).__name__}: {exc}"
    if any(p.search(text) for p in _NOT_MODEL_GONE_PATTERNS):
        return False
    return any(p.search(text) for p in _MODEL_GONE_PATTERNS)
