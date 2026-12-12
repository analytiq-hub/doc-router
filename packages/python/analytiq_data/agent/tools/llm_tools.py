"""
LLM tools for the agent: list enabled models available for prompts.
Uses get_async_db(analytiq_client) for all DB access.
"""
from __future__ import annotations

import logging
from typing import Any

import analytiq_data as ad

logger = logging.getLogger(__name__)


def _db(context: dict):
    return ad.common.get_async_db(context["analytiq_client"])


async def list_llm_models(context: dict, params: dict) -> dict[str, Any]:
    """Enabled LLM model names, and the default model that prompts without a model use."""
    org_id = context.get("organization_id")
    if not org_id:
        return {"error": "No organization context"}

    model_names = await ad.llm.enabled_models(org_id)
    try:
        default = await ad.llm.default_model(org_id)
    except ad.llm.NoLLMModelError:
        default = None
    # Prompts normally omit "model" and run on the default model.
    return {"models": model_names, "default_model": default}
