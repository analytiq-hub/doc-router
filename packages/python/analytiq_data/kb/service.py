"""Searching a scope, and preparing it (the knowledge base plan; delta's ``app/kb_search.py``).

* ``coverage``: how much of a scope is indexed, being indexed, or not, and how many pages of the rest
  would need OCR;
* ``prepare``: queue the index of what a scope is missing, asking first when OCR would read more than
  the team's ``auto_ocr_pages``;
* ``search``: the hybrid query over the passages of a scope (``query.py``), with neighbouring
  passages, answering from what is indexed with the coverage beside the results;
* ``document_states``: the scope's documents one by one, with their index state (a knowledge
  base's Documents tab);
* ``evict``: delete the passages of documents unused for ``eviction_days`` (OCR text stays).
"""

from __future__ import annotations

import logging
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Any

from bson import ObjectId

import analytiq_data as ad

from .config import KbConfig
from .embeddings import query_embedding
from .index import chunks_of, needs_index, queue_index
from .query import best_passages
from .scope import Scope, scope_filter

logger = logging.getLogger(__name__)

USED_EVERY = timedelta(hours=1)  # a search marks its documents used at most this often
STATES = ("indexed", "indexing", "skipped", "failed", "not_indexed", "not_ready")
DOC_FIELDS = {"_id": 1, "page_count": 1, "pages_counted": 1, "state": 1, "user_file_name": 1, "pdf_file_name": 1, "case_id": 1, "upload_date": 1}


class ScopeTooLarge(Exception):
    def __init__(self, documents: int, pages: int, limit: int):
        super().__init__(
            f"This scope has {pages:,} pages in {documents:,} documents; narrow it to {limit:,} pages or fewer"
        )
        self.documents, self.pages, self.limit = documents, pages, limit


def _db(analytiq_client):
    return analytiq_client.mongodb_async[analytiq_client.env]


def _pages(doc: dict) -> int:
    return int(doc.get("page_count") or 1)


def _not_ready(doc: dict) -> bool:
    """Still being converted to PDF: it cannot be indexed yet."""
    return not doc.get("pdf_file_name") and ad.common.doc.ocr_supported(doc.get("user_file_name", ""))


async def scope_documents(analytiq_client, team_id: str, scope: Scope | Sequence[Scope]) -> list[dict]:
    query = await scope_filter(_db(analytiq_client), team_id, scope)
    return await _db(analytiq_client).docs.find(query, DOC_FIELDS).sort([("upload_date", 1), ("_id", 1)]).to_list(None)


async def _rows(analytiq_client, doc_ids: list[str]) -> dict[str, dict]:
    if not doc_ids:
        return {}
    return {r["_id"]: r async for r in _db(analytiq_client).kb_docs.find({"_id": {"$in": doc_ids}})}


async def _has_ocr(analytiq_client, doc_ids: list[str]) -> set[str]:
    """The documents that have an OCR result."""
    if not doc_ids:
        return set()
    names = [f"{d}{suffix}" for d in doc_ids for suffix in ("_json", "_list")]
    found = _db(analytiq_client)["ocr.files"].find({"filename": {"$in": names}}, {"filename": 1})
    return {f["filename"].rsplit("_", 1)[0] async for f in found}


async def check_scope_size(analytiq_client, team_id: str, scope: Scope | Sequence[Scope], cfg: KbConfig) -> list[dict]:
    """The scope's documents; ``ScopeTooLarge`` when they have more pages than the team allows."""
    docs = await scope_documents(analytiq_client, team_id, scope)
    pages = sum(_pages(d) for d in docs)
    if pages > cfg.scope_page_limit:
        raise ScopeTooLarge(len(docs), pages, cfg.scope_page_limit)
    return docs


def _state(doc: dict, row: dict | None) -> str:
    if _not_ready(doc):
        return "not_ready"
    if row and row.get("completed_at") is not None:
        return "indexed" if (row.get("chunk_count") or 0) > 0 else "skipped"
    status = (row or {}).get("status")
    if status in ("queued", "running"):
        return "indexing"
    if status == "failed":
        return "failed"
    return "not_indexed"


async def coverage(analytiq_client, team_id: str, scope: Scope | Sequence[Scope], cfg: KbConfig, docs: list[dict] | None = None) -> dict:
    """The scope's documents and pages by state, and the OCR a preparation would run:

    * ``indexed``: has passages (searchable, even if stale);  ``skipped``: indexed, no text;
    * ``indexing``: queued or running;  ``failed``: its last attempt failed;
    * ``not_ready``: still being converted to PDF;  ``not_indexed``: the rest.
    """
    if docs is None:
        docs = await scope_documents(analytiq_client, team_id, scope)
    ids = [str(d["_id"]) for d in docs]
    rows = await _rows(analytiq_client, ids)
    with_ocr = await _has_ocr(analytiq_client, ids)
    documents = {"total": len(docs), **{s: 0 for s in STATES}}
    pages = {"total": sum(_pages(d) for d in docs), **{s: 0 for s in STATES}}
    ocr = {"documents": 0, "pages": 0, "uncounted_documents": 0}
    for doc in docs:
        doc_id = str(doc["_id"])
        state = _state(doc, rows.get(doc_id))
        documents[state] += 1
        pages[state] += _pages(doc)
        # What a preparation would OCR: what it would index that needs OCR and has none yet.
        todo = state in ("not_indexed", "failed")
        if todo and doc_id not in with_ocr and ad.common.doc.ocr_supported(doc.get("user_file_name", "")):
            ocr["documents"] += 1
            ocr["pages"] += _pages(doc)
            if not doc.get("pages_counted"):
                ocr["uncounted_documents"] += 1
    return {
        "documents": documents,
        "pages": pages,
        "ocr": ocr,
        "page_limit": cfg.scope_page_limit,
        "auto_ocr_pages": cfg.auto_ocr_pages,
    }


async def document_states(
    analytiq_client,
    team_id: str,
    scope: Scope | Sequence[Scope],
    *,
    states: Sequence[str] = (),
    skip: int = 0,
    limit: int = 50,
) -> dict:
    """The scope's documents, oldest upload first, each with its state (as ``coverage`` counts them),
    its passages and its last error; ``states`` keeps only those. ``total_count`` is after that filter,
    ``counts`` before it."""
    docs = await scope_documents(analytiq_client, team_id, scope)
    rows = await _rows(analytiq_client, [str(d["_id"]) for d in docs])
    counts = {s: 0 for s in STATES}
    listed = []
    for doc in docs:
        row = rows.get(str(doc["_id"]))
        state = _state(doc, row)
        counts[state] += 1
        if not states or state in states:
            listed.append((doc, row or {}, state))
    return {
        "documents": [
            {
                "document_id": str(doc["_id"]),
                "document_name": doc.get("user_file_name") or "",
                "case_id": doc.get("case_id"),
                "upload_date": doc.get("upload_date"),
                "page_count": _pages(doc),
                "state": state,
                "status_detail": row.get("status_detail"),
                "error": row.get("error"),
                "chunk_count": row.get("chunk_count"),
                "completed_at": row.get("completed_at"),
            }
            for doc, row, state in listed[skip : skip + limit]
        ],
        "total_count": len(listed),
        "counts": counts,
        "skip": skip,
        "limit": limit,
    }


async def prepare(analytiq_client, team_id: str, scope: Scope | Sequence[Scope], cfg: KbConfig, *, confirm: bool) -> dict:
    """Queue the index of the scope's documents that are not indexed (or whose last attempt
    failed). When their OCR is more than ``auto_ocr_pages`` it queues nothing until ``confirm``."""
    docs = await check_scope_size(analytiq_client, team_id, scope, cfg)
    found = await coverage(analytiq_client, team_id, scope, cfg, docs)
    if found["ocr"]["pages"] > cfg.auto_ocr_pages and not confirm:
        return {"status": "confirmation_required", "queued": 0, "coverage": found}
    rows = await _rows(analytiq_client, [str(d["_id"]) for d in docs])
    ids = [str(d["_id"]) for d in docs if not _not_ready(d) and needs_index(rows.get(str(d["_id"])))]
    await queue_index(analytiq_client, team_id, ids)
    return {"status": "queued" if ids else "ready", "queued": len(ids), "coverage": found}


# -- search ---------------------------------------------------------------------------------------


@dataclass(frozen=True)
class Hit:
    document_id: str
    chunk_index: int
    content: str
    document_name: str
    case_id: str | None
    page_start: int
    page_end: int
    heading_path: str | None
    chunk_type: str
    is_matched: bool
    relevance: float | None
    # A match's place in the results (1 is the best, counting ``skip``); None for a neighbour.
    rank: int | None = None
    # A neighbour's match (its ``rank``); None for a match.
    neighbor_of: int | None = None
    # The branches that found a match: "lexical" (its words), "semantic" (its meaning).
    matched_by: tuple[str, ...] = ()


async def search(
    analytiq_client,
    team_id: str,
    scope: Scope | Sequence[Scope],
    query: str,
    cfg: KbConfig,
    *,
    top_k: int,
    skip: int,
    neighbors: int,
    docs: list[dict] | None = None,
) -> list[Hit]:
    """The best passages of the scope for the query, with ``neighbors`` passages either side of
    each, best match first (a match's neighbours follow it, in document order). A match is a match
    wherever it shows: one next to a better match is listed there as a match (with its own rank),
    not as that match's neighbour."""
    if docs is None:
        docs = await scope_documents(analytiq_client, team_id, scope)
    rows = await _rows(analytiq_client, [str(d["_id"]) for d in docs])
    indexed = [str(d["_id"]) for d in docs if (rows.get(str(d["_id"])) or {}).get("chunk_count")]
    if not indexed:
        return []
    vector = await query_embedding(analytiq_client, team_id, cfg.embedding_model, query)
    collection = chunks_of(analytiq_client, team_id)
    best = await best_passages(collection, query, vector, indexed, top_k=top_k, skip=skip)
    if not best:
        return []
    wanted = [
        {"document_id": b["document_id"], "chunk_index": {"$gte": max(0, b["chunk_index"] - neighbors), "$lte": b["chunk_index"] + neighbors}}
        for b in best
    ]
    chunks = {
        (c["document_id"], c["chunk_index"]): c
        async for c in collection.find({"$or": wanted}, {"embedding": 0})
    }
    by_id = {str(d["_id"]): d for d in docs}
    ranked = {(b["document_id"], b["chunk_index"]): (skip + i + 1, b) for i, b in enumerate(best)}
    hits: list[Hit] = []
    seen: set[tuple[str, int]] = set()
    for b in best:
        own_rank = ranked[(b["document_id"], b["chunk_index"])][0]
        for index in range(max(0, b["chunk_index"] - neighbors), b["chunk_index"] + neighbors + 1):
            key = (b["document_id"], index)
            chunk = chunks.get(key)
            if chunk is None or key in seen:
                continue
            seen.add(key)
            doc = by_id.get(b["document_id"], {})
            match = ranked.get(key)
            matched = match is not None
            hits.append(
                Hit(
                    document_id=b["document_id"],
                    chunk_index=index,
                    content=chunk["chunk_text"],
                    document_name=doc.get("user_file_name", ""),
                    case_id=doc.get("case_id"),
                    page_start=chunk.get("page_start", 1),
                    page_end=chunk.get("page_end", 1),
                    heading_path=chunk.get("heading_path"),
                    chunk_type=chunk.get("chunk_type", "prose"),
                    is_matched=matched,
                    relevance=float(match[1].get("score") or 0) if match else None,
                    rank=match[0] if match else None,
                    neighbor_of=None if matched else own_rank,
                    matched_by=tuple(match[1].get("matched_by") or ()) if match else (),
                )
            )
    return hits


async def mark_used(analytiq_client, doc_ids: list[str]) -> None:
    """Note that a search used these indexed documents (for eviction), once an hour each."""
    if not doc_ids:
        return
    now = datetime.now(UTC)
    await _db(analytiq_client).kb_docs.update_many(
        {
            "_id": {"$in": doc_ids},
            "completed_at": {"$ne": None},
            "chunk_count": {"$gt": 0},
            "$or": [{"last_used_at": None}, {"last_used_at": {"$lt": now - USED_EVERY}}],
        },
        {"$set": {"last_used_at": now}},
    )


# -- eviction -------------------------------------------------------------------------------------


async def evict(analytiq_client, team_id: str, cfg: KbConfig) -> int:
    """Delete the passages of documents unused for ``eviction_days``, except those a kept tag pins.
    Their rows become ``evicted``; the OCR result is untouched, so indexing them again costs only
    the embedding. Returns how many documents were evicted."""
    db = _db(analytiq_client)
    cutoff = datetime.now(UTC) - timedelta(days=cfg.eviction_days)
    pinned = set(await db.kb_pins.distinct("document_id", {"team_id": team_id}))
    ids = [
        r["_id"]
        async for r in db.kb_docs.find(
            {
                "team_id": team_id,
                "status": "completed",
                "chunk_count": {"$gt": 0},
                "$or": [
                    {"last_used_at": {"$lt": cutoff}},
                    {"last_used_at": None, "completed_at": {"$lt": cutoff}},
                ],
            },
            {"_id": 1},
        )
        if r["_id"] not in pinned
    ]
    if not ids:
        return 0
    await chunks_of(analytiq_client, team_id).delete_many({"document_id": {"$in": ids}})
    await db.kb_docs.update_many(
        {"_id": {"$in": ids}},
        {
            "$set": {
                "status": "evicted",
                "status_detail": f"Not used for {cfg.eviction_days} days",
                "error": None,
                "ocr_version": None,
                "chunk_config": None,
                "model": None,
                "chunk_count": None,
                "completed_at": None,
                "updated_at": datetime.now(UTC),
            }
        },
    )
    return len(ids)


def scope_dict(scope: Scope) -> dict[str, Any]:
    """A scope as stored and returned (empty parts left out, as delta returns it)."""
    return scope.model_dump(mode="json", exclude_defaults=True) or {}


def object_id(value: str) -> ObjectId:
    return ObjectId(value)


async def search_knowledge_base(
    analytiq_client, team_id: str, kb_id: str, query: str, *, top_k: int = 5, neighbors: int | None = None
) -> list[Hit]:
    """Search a knowledge base's scope (for the agent and the flows' ``kb_tool`` node). Only what is
    indexed is searched. ``ValueError`` for an unknown knowledge base."""
    from .index import team_kb_config
    from .scope import scope_of

    db = _db(analytiq_client)
    kb = await db.knowledge_bases.find_one({"_id": ObjectId(kb_id), "team_id": team_id}) if ObjectId.is_valid(str(kb_id)) else None
    if kb is None:
        raise ValueError("Knowledge base not found")
    cfg = await team_kb_config(analytiq_client, team_id)
    scope = scope_of(kb.get("scope"))
    docs = await check_scope_size(analytiq_client, team_id, scope, cfg)
    hits = await search(
        analytiq_client, team_id, scope, query, cfg,
        top_k=top_k, skip=0, neighbors=cfg.coalesce_neighbors if neighbors is None else neighbors, docs=docs,
    )
    await mark_used(analytiq_client, sorted({h.document_id for h in hits}))
    return hits
