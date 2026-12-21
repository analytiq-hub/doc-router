"""Embedding text through LiteLLM (the knowledge base plan; delta's ``analytiq_data/kb/embeddings.py``).

``embed`` calls ``ad.llm.aembedding`` (the provider's credentials and concurrency limit, as a
completion) in batches. ``kind`` says what the text is for: an asymmetric model (Cohere) embeds a
document and a query differently. A failure that retrying cannot fix (an unknown or disabled model,
a bad request) is ``EmbeddingError``; a throttle or a timeout is retried, then raised as it is.

Embeddings are metered in SPUs, as doc-router meters them (delta leaves cost out): one SPU per
``EMBEDDINGS_PER_SPU`` passages, one per query.
"""

from __future__ import annotations

import asyncio
import logging
import math
from collections import OrderedDict
from dataclasses import dataclass
from typing import Literal

import analytiq_data as ad

from .models import EMBEDDING_MODELS

logger = logging.getLogger(__name__)

Kind = Literal["document", "query"]
BATCH_SIZE = 96  # Cohere's limit per call
RETRIES = 3
RETRY_BASE_SECS = 1.0
EMBEDDINGS_PER_SPU = 250


class EmbeddingError(RuntimeError):
    """The text cannot be embedded, and trying again will not help."""


@dataclass(frozen=True)
class Embedded:
    model: str
    vectors: list[list[float]]
    tokens: int
    cost: float


def spus_for(count: int, kind: Kind) -> int:
    return 1 if kind == "query" else math.ceil(count / EMBEDDINGS_PER_SPU)


def _is_retryable(error: Exception) -> bool:
    import litellm

    return isinstance(
        error,
        litellm.RateLimitError
        | litellm.Timeout
        | litellm.ServiceUnavailableError
        | litellm.APIConnectionError
        | litellm.InternalServerError,
    )


def _cost(response, model: str) -> float:
    try:
        import litellm

        return float(litellm.completion_cost(completion_response=response, model=model) or 0.0)
    except Exception:
        return 0.0


async def embed(analytiq_client, team_id: str, model_id: str, texts: list[str], *, kind: Kind) -> Embedded:
    """The embeddings of ``texts``, in order, metered to the team."""
    import litellm

    model = EMBEDDING_MODELS.get(model_id)
    if model is None:
        raise EmbeddingError(f"{model_id} is not an embedding model of the knowledge base")
    if not texts:
        return Embedded(model=model.id, vectors=[], tokens=0, cost=0.0)
    spus = spus_for(len(texts), kind)
    await ad.payments.check_spu_limits(team_id, spus)
    extra = {}
    if model.asymmetric:
        extra["input_type"] = "search_document" if kind == "document" else "search_query"
    vectors: list[list[float]] = []
    tokens = 0
    cost = 0.0
    for start in range(0, len(texts), BATCH_SIZE):
        batch = texts[start : start + BATCH_SIZE]
        for attempt in range(1, RETRIES + 1):
            try:
                response = await ad.llm.aembedding(analytiq_client, model.id, batch, **extra)
                break
            except litellm.BadRequestError as e:
                raise EmbeddingError(f"The model refused the text: {e}") from None
            except ValueError as e:  # no provider or no key
                raise EmbeddingError(str(e)) from None
            except Exception as e:
                if attempt == RETRIES or not _is_retryable(e):
                    raise
                delay = RETRY_BASE_SECS * 2 ** (attempt - 1)
                logger.warning(f"Embedding with {model.id} failed ({e}); retrying in {delay} s")
                await asyncio.sleep(delay)
        data = sorted(response.data, key=lambda d: d["index"])
        if len(data) != len(batch):
            raise EmbeddingError(f"{model.id} returned {len(data)} embeddings for {len(batch)} texts")
        batch_vectors = [d["embedding"] for d in data]
        if any(len(v) != model.width for v in batch_vectors):
            raise EmbeddingError(f"{model.id} returned vectors of width {len(batch_vectors[0])}, not {model.width}")
        vectors.extend(batch_vectors)
        tokens += int(getattr(getattr(response, "usage", None), "total_tokens", 0) or 0)
        cost += _cost(response, model.id)
    try:
        await ad.payments.record_spu_usage(
            team_id=team_id,
            spus=spus,
            llm_provider=ad.llm.get_llm_model_provider(model.id),
            llm_model=model.id,
            actual_cost=cost,
        )
    except Exception as e:  # metering must not fail the index
        logger.error(f"{team_id}: could not record the SPU usage of {len(texts)} embedding(s): {e}")
    return Embedded(model=model.id, vectors=vectors, tokens=tokens, cost=cost)


_QUERY_EMBEDDINGS: OrderedDict[tuple[str, str], list[float]] = OrderedDict()
_QUERY_EMBEDDINGS_MAX = 256


async def query_embedding(analytiq_client, team_id: str, model: str, query: str) -> list[float]:
    """The query's embedding; the last 256 are remembered in this process."""
    key = (model, query)
    if key in _QUERY_EMBEDDINGS:
        _QUERY_EMBEDDINGS.move_to_end(key)
        return _QUERY_EMBEDDINGS[key]
    made = await embed(analytiq_client, team_id, model, [query], kind="query")
    vector = made.vectors[0]
    _QUERY_EMBEDDINGS[key] = vector
    if len(_QUERY_EMBEDDINGS) > _QUERY_EMBEDDINGS_MAX:
        _QUERY_EMBEDDINGS.popitem(last=False)
    return vector
