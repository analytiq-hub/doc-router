"""Bedrock model IDs (docs/aws_region_support_plan.md, section 2).

Catalog names have no region prefix (``anthropic.claude-sonnet-4-6``). The ID called is computed from the
Bedrock region and scope (System > AWS):

- ``profile`` models (Claude, GPT-6.x): ``global.<model>`` with scope ``global``; ``us.`` / ``eu.`` /
  ``apac.`` by the region's geography with scope ``geo``.
- ``geo`` models (geography profiles only, e.g. Pixtral): ``us.`` / ``eu.`` / ``apac.`` whatever the scope.
- ``base`` models (GPT-OSS, Mistral, embeddings): the catalog name, in the region.

Stored names with a prefix (``us.anthropic.claude-sonnet-4-6``, from before) resolve to the catalog name,
so prompts and settings keep working without a migration.
"""

from __future__ import annotations

import logging

import litellm

logger = logging.getLogger(__name__)

__all__ = [
    "BEDROCK_MODEL_KINDS",
    "bedrock_geography",
    "bedrock_invoke_id",
    "bedrock_litellm_model",
    "canonical_model",
    "is_bedrock_catalog_model",
]

# How each catalog model is called (see the module docstring).
BEDROCK_MODEL_KINDS: dict[str, str] = {
    "anthropic.claude-haiku-4-5-20251001-v1:0": "profile",
    "anthropic.claude-sonnet-4-5-20250929-v1:0": "profile",
    "anthropic.claude-opus-4-5-20251101-v1:0": "profile",
    "anthropic.claude-sonnet-4-6": "profile",
    "anthropic.claude-opus-4-6-v1": "profile",
    "anthropic.claude-haiku-5-5": "profile",
    "anthropic.claude-sonnet-5-5": "profile",
    "anthropic.claude-opus-5-5": "profile",
    "anthropic.claude-fable-5-2": "profile",
    "openai.gpt-6.3-astra": "profile",
    "openai.gpt-6.2-sol": "profile",
    "openai.gpt-6.1-terra": "profile",
    "openai.gpt-6-luna": "profile",
    "openai.gpt-oss-120b-1:0": "base",
    "openai.gpt-oss-20b-1:0": "base",
    "mistral.mistral-large-3-675b-instruct": "base",
    "mistral.magistral-small-2509": "base",
    "mistral.ministral-3-14b-instruct": "base",
    "mistral.pixtral-large-2502-v1:0": "geo",
    "cohere.embed-v4:0": "base",
    "amazon.titan-embed-text-v2:0": "base",
}

_PREFIXES = ("global.", "us-gov.", "us.", "eu.", "apac.", "jp.", "au.", "ca.")


def canonical_model(name: str | None) -> str | None:
    """The catalog name for a Bedrock name stored with a region prefix; other names unchanged."""
    if not name:
        return name
    for prefix in _PREFIXES:
        if name.startswith(prefix) and name[len(prefix):] in BEDROCK_MODEL_KINDS:
            return name[len(prefix):]
    return name


def is_bedrock_catalog_model(name: str | None) -> bool:
    return canonical_model(name) in BEDROCK_MODEL_KINDS


def bedrock_geography(region: str) -> str | None:
    """The inference profile prefix for a region's geography (us, eu, apac, us-gov), or None."""
    if region.startswith("us-gov-"):
        return "us-gov"
    if region.startswith(("us-", "ca-")):
        return "us"
    if region.startswith("eu-"):
        return "eu"
    if region.startswith("ap-"):
        return "apac"
    return None


def bedrock_invoke_id(model: str, region: str, scope: str) -> str:
    """The Bedrock model ID to call for a catalog model (or an old prefixed name) in a region."""
    m = canonical_model(model) or model
    kind = BEDROCK_MODEL_KINDS.get(m)
    if kind is None:
        return model  # not a catalog model: called as given
    if kind == "base":
        return m
    geo = bedrock_geography(region)
    if kind == "profile" and (scope != "geo" or geo is None):
        return f"global.{m}"
    if geo:
        return f"{geo}.{m}"
    return m  # geography-only model in a region without a geography profile: let Bedrock answer


def bedrock_litellm_model(model: str, region: str, scope: str, *, embedding: bool = False) -> str:
    """The LiteLLM model string: the Converse route for chat, InvokeModel for embeddings."""
    invoke_id = bedrock_invoke_id(model, region, scope)
    return f"bedrock/{invoke_id}" if embedding else f"bedrock/converse/{invoke_id}"


def _register_catalog_names() -> None:
    """Catalog names LiteLLM knows only with a prefix (e.g. ``global.openai.gpt-6.3-astra``) are registered
    under the catalog name, with the same model data, so capability lookups and the provider list work."""
    missing = {}
    for model in BEDROCK_MODEL_KINDS:
        if model in litellm.model_cost:
            continue
        for prefix in ("global.", "us.", "eu.", "apac."):
            info = litellm.model_cost.get(prefix + model)
            if info:
                missing[model] = dict(info)
                break
    if missing:
        # register_model prints LiteLLM's provider-list banner for these names; it is noise here.
        quiet = litellm.suppress_debug_info
        litellm.suppress_debug_info = True
        try:
            litellm.register_model(missing)
        finally:
            litellm.suppress_debug_info = quiet


_register_catalog_names()
