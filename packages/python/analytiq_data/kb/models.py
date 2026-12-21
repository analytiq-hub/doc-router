"""The embedding models a team's knowledge base can use (the knowledge base plan, 3; delta's
``analytiq_data/kb/models.py``).

delta offers two Bedrock models, Titan V2 by default; doc-router offers them, with the same default, and
OpenAI's two (docs/knowledge_base_scope_plan.md, "Deviations"). A model must also be enabled under
System > LLM to be used.
"""

from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class EmbeddingModel:
    id: str  # the LiteLLM model id, as in ``llm_providers.litellm_models_available``
    name: str
    provider: str  # the ``llm_providers`` name
    width: int
    max_input_tokens: int
    price_per_million_tokens: float  # USD, from LiteLLM's price list
    # An asymmetric model embeds a document and a query differently (``input_type``).
    asymmetric: bool
    description: str


OPENAI_SMALL = EmbeddingModel(
    id="text-embedding-3-small",
    name="OpenAI text-embedding-3-small",
    provider="openai",
    width=1536,
    max_input_tokens=8191,
    price_per_million_tokens=0.02,
    asymmetric=False,
    description="Cheap and good for most documents; needs an OpenAI key.",
)

OPENAI_LARGE = EmbeddingModel(
    id="text-embedding-3-large",
    name="OpenAI text-embedding-3-large",
    provider="openai",
    width=3072,
    max_input_tokens=8191,
    price_per_million_tokens=0.13,
    asymmetric=False,
    description="Better retrieval than small; 6.5 times the price and twice the storage.",
)

TITAN_V2 = EmbeddingModel(
    id="amazon.titan-embed-text-v2:0",
    name="Amazon Titan Text Embeddings V2",
    provider="bedrock",
    width=1024,
    max_input_tokens=8192,
    price_per_million_tokens=0.02,
    asymmetric=False,
    description="The default: AWS-native, the cheapest and the smallest vectors.",
)

COHERE_V4 = EmbeddingModel(
    id="cohere.embed-v4:0",
    name="Cohere Embed v4",
    provider="bedrock",
    width=1536,
    max_input_tokens=128000,
    price_per_million_tokens=0.12,
    asymmetric=True,
    description="Stronger published retrieval and multilingual; 6 times the price of Titan.",
)

EMBEDDING_MODELS: dict[str, EmbeddingModel] = {
    m.id: m for m in (TITAN_V2, COHERE_V4, OPENAI_SMALL, OPENAI_LARGE)
}
DEFAULT_EMBEDDING_MODEL = TITAN_V2.id
