"""The hybrid query of a knowledge base search (the knowledge base plan, 4; delta's
``analytiq_data/kb/query.py``, on MongoDB Search).

Two branches over the passages of a scope, fused by reciprocal rank (``$rankFusion``, k = 60):

* **semantic**: ``$vectorSearch`` on the team's passage collection, exact (no approximation: a scope
  is a few thousand passages, the page limit), filtered to the scope's documents;
* **lexical**: ``$search`` on ``chunk_text`` and ``heading_path``, filtered the same way.

Each passage says which branches found it (``matched_by``: ``lexical``, ``semantic``), from the
fusion's score details: a search can then show whether its words were found or only its meaning.

The weights follow the query's shape (doc-router's heuristic, as delta): short or code-like queries
lean lexical, long questions semantic. A MongoDB without ``$rankFusion`` answers with the semantic
branch alone.
"""

from __future__ import annotations

import logging
import re
from typing import Any

from analytiq_data.kb_search_indexes import KB_LEXICAL_INDEX_NAME, KB_VECTOR_INDEX_NAME

logger = logging.getLogger(__name__)


def fusion_weights(query: str) -> tuple[float, float]:
    """``(lexical, semantic)`` weights from the query's shape (doc-router's heuristic)."""
    q = query.strip()
    words = q.split()
    if not q:
        return 0.5, 0.5
    if len(words) >= 8:
        return 0.2, 0.8
    if len(words) <= 3:
        return 0.6, 0.4
    if re.search(r"[A-Z]{2,}[0-9A-Z]|\b[A-Z]{1,4}[0-9]{2,}\b|\b[A-Z0-9_-]{4,}\b", q):
        return 0.7, 0.3
    return 0.4, 0.6


def branch_limit(top_k: int, skip: int = 0) -> int:
    """How many passages each branch keeps before fusion: about 5 times what is asked for."""
    return min(max(5 * (top_k + skip), 25), 200)


def _vector_stage(vector: list[float], doc_ids: list[str], limit: int) -> dict[str, Any]:
    return {
        "$vectorSearch": {
            "index": KB_VECTOR_INDEX_NAME,
            "path": "embedding",
            "queryVector": vector,
            "exact": True,
            "limit": limit,
            "filter": {"document_id": {"$in": doc_ids}},
        }
    }


def _lexical_stage(query: str, doc_ids: list[str]) -> dict[str, Any]:
    return {
        "$search": {
            "index": KB_LEXICAL_INDEX_NAME,
            "compound": {
                "must": [{"text": {"query": query.strip(), "path": ["chunk_text", "heading_path"]}}],
                "filter": [{"in": {"path": "document_id", "value": doc_ids}}],
            },
        }
    }


def hybrid_pipeline(
    query: str, vector: list[float], doc_ids: list[str], *, top_k: int, skip: int
) -> list[dict[str, Any]]:
    branch = branch_limit(top_k, skip)
    w_lex, w_sem = fusion_weights(query)
    return [
        {
            "$rankFusion": {
                "input": {
                    "pipelines": {
                        "lexical": [_lexical_stage(query, doc_ids), {"$limit": branch}],
                        "semantic": [_vector_stage(vector, doc_ids, branch)],
                    }
                },
                "combination": {"weights": {"lexical": w_lex, "semantic": w_sem}},
                "scoreDetails": True,
            }
        },
        {"$addFields": {"score": {"$meta": "score"}, "details": {"$meta": "scoreDetails"}}},
        {"$skip": skip},
        {"$limit": top_k},
        {"$project": {"document_id": 1, "chunk_index": 1, "score": 1, "details": 1}},
    ]


def matched_by(details: dict | None) -> list[str]:
    """The branches that ranked the passage, from ``$rankFusion``'s score details (a branch that did
    not return it has the rank ``"NA"``)."""
    return [
        d["inputPipelineName"]
        for d in (details or {}).get("details") or []
        if isinstance(d.get("rank"), int) and d.get("inputPipelineName") in ("lexical", "semantic")
    ]


def vector_pipeline(vector: list[float], doc_ids: list[str], *, top_k: int, skip: int) -> list[dict[str, Any]]:
    return [
        _vector_stage(vector, doc_ids, top_k + skip),
        {"$addFields": {"score": {"$meta": "vectorSearchScore"}}},
        {"$skip": skip},
        {"$limit": top_k},
        {"$project": {"document_id": 1, "chunk_index": 1, "score": 1}},
    ]


def rank_fusion_unsupported(err: Exception) -> bool:
    msg = str(err).lower()
    return (
        "rankfusion" in msg
        or ("unrecognized" in msg and "stage" in msg)
        or ("unknown" in msg and "stage" in msg)
        or ("not supported" in msg and "search" in msg)
    )


async def best_passages(
    chunks, query: str, vector: list[float], doc_ids: list[str], *, top_k: int, skip: int
) -> list[dict[str, Any]]:
    """``(document_id, chunk_index, score, matched_by)`` of the best passages of the documents, best
    first."""
    if not doc_ids:
        return []
    try:
        rows = await chunks.aggregate(hybrid_pipeline(query, vector, doc_ids, top_k=top_k, skip=skip)).to_list(None)
        for row in rows:
            row["matched_by"] = matched_by(row.pop("details", None))
        return rows
    except Exception as e:
        if not rank_fusion_unsupported(e):
            raise
        logger.warning(f"$rankFusion unavailable, searching by vector only: {e}")
    rows = await chunks.aggregate(vector_pipeline(vector, doc_ids, top_k=top_k, skip=skip)).to_list(None)
    for row in rows:
        row["matched_by"] = ["semantic"]
    return rows
