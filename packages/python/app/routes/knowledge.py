"""The knowledge base's routes (docs/knowledge_base_scope_plan.md; delta's ``app/routes/knowledge.py``,
the same paths and shapes).

Kept tags (the documents a tag keeps indexed, up to a page limit):

* ``GET /v0/teams/{team}/knowledge/kept-tags``: each kept tag's documents and pages: tagged, kept
  indexed, waiting;
* ``POST .../knowledge/kept-tags/preview``: what keeping a tag with a page limit would do;
* ``PUT .../knowledge/kept-tags``: set the list (team admins); asks for ``confirm`` when the OCR it
  starts is more than ``auto_ocr_pages``.

Searching a scope and preparing it:

* ``POST /v0/teams/{team}/knowledge/search``: the best passages of a scope for a query (hybrid: by
  meaning and by words), from what is indexed, with the scope's coverage beside them;
* ``POST /v0/teams/{team}/knowledge/coverage``: how much of a scope is indexed, and the OCR a
  preparation would run;
* ``POST /v0/teams/{team}/knowledge/prepare``: queue the index of what a scope is missing
  (``runs.execute``); above ``auto_ocr_pages`` of OCR it asks for ``confirm`` first.

The index of one document:

* ``POST /v0/teams/{team}/knowledge/index/{document_id}?force=``: queue the document's index;
* ``GET /v0/teams/{team}/knowledge/index/{document_id}``: its status, and whether it is current;
* ``GET /v0/teams/{team}/knowledge/index/{document_id}/passages``: its passages, in order (paged).

A scope's documents, each with its index state (``POST /v0/teams/{team}/knowledge/documents``).
Added in doc-router and delta together, after the port.
"""

from __future__ import annotations

import logging
from datetime import datetime

from bson import ObjectId
from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, Field, ValidationError

import analytiq_data as ad
from analytiq_data.kb import KeptTag, Scope, ScopeTooLarge, apply_kb_config_update, merge_kb_config
from analytiq_data.kb.embeddings import EmbeddingError
from analytiq_data.kb.index import chunks_of, passages_current, queue_index, read_chunks, team_kb_config
from analytiq_data.kb.kept import kept_summary, preview, rebalance, validate_kept_tags
from analytiq_data.kb.scope import ScopeFilter, scope_of
from analytiq_data.kb.service import STATES, check_scope_size, coverage, document_states, mark_used, prepare, search
from app.models import User
from app.team_auth import (
    require_team_admin_capability,
    require_team_config_read,
    require_team_documents_read,
    require_team_runs_execute,
)

logger = logging.getLogger(__name__)

knowledge_router = APIRouter(tags=["knowledge"])


def _client():
    return ad.common.get_analytiq_client()


def _db():
    return ad.common.get_async_db()


class KbDocumentIndex(BaseModel):
    document_id: str
    status: str | None = None
    status_detail: str | None = None
    error: str | None = None
    chunk_count: int | None = None
    model: str | None = None
    completed_at: datetime | None = None
    # The passages were made from the present OCR result, with the present chunking settings and
    # embedding model (otherwise the next index replaces them).
    current: bool = False


async def _document(team_id: str, document_id: str) -> dict:
    doc = (
        await _db().docs.find_one({"_id": ObjectId(document_id), "team_id": team_id})
        if ObjectId.is_valid(document_id)
        else None
    )
    if doc is None:
        raise HTTPException(status_code=404, detail="Document not found")
    return doc


@knowledge_router.post("/v0/teams/{team_id}/knowledge/index/{document_id}")
async def index_document(
    team_id: str,
    document_id: str,
    force: bool = Query(False, description="Make the passages again even if they are current"),
    current_user: User = Depends(require_team_runs_execute),
):
    """Queue the document's index. A document whose PDF is not ready (an Office or text file being
    converted) is refused: its text does not exist yet."""
    doc = await _document(team_id, document_id)
    if not doc.get("pdf_file_name") and ad.common.doc.ocr_supported(doc.get("user_file_name", "")):
        raise HTTPException(status_code=409, detail="Cannot index: the document is still being converted")
    await queue_index(_client(), team_id, [document_id], force=force)
    return {"status": "queued", "document_id": document_id}


@knowledge_router.get("/v0/teams/{team_id}/knowledge/index/{document_id}", response_model=KbDocumentIndex)
async def get_document_index(team_id: str, document_id: str, current_user: User = Depends(require_team_documents_read)):
    doc = await _document(team_id, document_id)
    client = _client()
    cfg = await team_kb_config(client, team_id)
    row = await _db().kb_docs.find_one({"_id": document_id}) or {}
    current = passages_current(row, cfg, await ad.kb.index.ocr_version(client, doc))
    return KbDocumentIndex(
        document_id=document_id,
        status=row.get("status"),
        status_detail=row.get("status_detail"),
        error=row.get("error"),
        chunk_count=row.get("chunk_count"),
        model=row.get("model"),
        completed_at=row.get("completed_at"),
        current=current,
    )


class KbScopeRequest(BaseModel):
    scope: Scope


class KbPassage(BaseModel):
    chunk_index: int
    content: str
    token_count: int
    page_start: int
    page_end: int
    heading_path: str | None = None
    chunk_type: str


class KbPassagesResponse(BaseModel):
    document_id: str
    passages: list[KbPassage]
    total_count: int
    skip: int
    limit: int


@knowledge_router.get(
    "/v0/teams/{team_id}/knowledge/index/{document_id}/passages", response_model=KbPassagesResponse
)
async def get_document_passages(
    team_id: str,
    document_id: str,
    skip: int = Query(0, ge=0),
    limit: int = Query(50, ge=1, le=500),
    current_user: User = Depends(require_team_documents_read),
):
    """The document's passages as the index holds them (text, pages, heading, kind), in document
    order: what a search can find. None when the document is not indexed."""
    await _document(team_id, document_id)
    client = _client()
    total = await chunks_of(client, team_id).count_documents({"document_id": document_id})
    chunks = await read_chunks(client, team_id, document_id, skip=skip, limit=limit) if total else []
    return KbPassagesResponse(
        document_id=document_id,
        passages=[
            KbPassage(
                chunk_index=c.index,
                content=c.text,
                token_count=c.token_count,
                page_start=c.page_start,
                page_end=c.page_end,
                heading_path=c.heading_path,
                chunk_type=c.chunk_type,
            )
            for c in chunks
        ],
        total_count=total,
        skip=skip,
        limit=limit,
    )


class KbScopeDocument(BaseModel):
    document_id: str
    document_name: str
    case_id: str | None = None
    upload_date: datetime | None = None
    page_count: int
    # indexed, indexing, skipped (no text), failed, not_indexed, not_ready (still being converted)
    state: str
    status_detail: str | None = None
    error: str | None = None
    chunk_count: int | None = None
    completed_at: datetime | None = None


class KbScopeDocumentsResponse(BaseModel):
    documents: list[KbScopeDocument]
    total_count: int
    counts: dict[str, int]
    skip: int
    limit: int


def check_states(states: list[str]) -> list[str]:
    unknown = [s for s in states if s not in STATES]
    if unknown:
        raise HTTPException(status_code=400, detail=f"Unknown state {unknown[0]!r}; one of {', '.join(STATES)}")
    return states


class KbScopeDocumentsRequest(KbScopeRequest):
    states: list[str] = Field(default_factory=list)
    skip: int = Field(default=0, ge=0)
    limit: int = Field(default=50, ge=1, le=500)


@knowledge_router.post("/v0/teams/{team_id}/knowledge/documents", response_model=KbScopeDocumentsResponse)
async def scope_documents_list(
    team_id: str, request: KbScopeDocumentsRequest, current_user: User = Depends(require_team_documents_read)
):
    """The scope's documents, oldest upload first, each with its index state, passages and last
    error; ``states`` keeps only those states (``counts`` has them all)."""
    return await document_states(
        _client(), team_id, request.scope, states=check_states(request.states), skip=request.skip, limit=request.limit
    )


# -- search, coverage and preparation -------------------------------------------------------------


class KbSearchRequest(BaseModel):
    query: str = Field(min_length=1, max_length=2000)
    scope: Scope | None = None
    top_k: int = Field(default=5, ge=1, le=20)
    skip: int = Field(default=0, ge=0)
    # Neighbouring passages returned either side of a match; the team's setting if absent.
    coalesce_neighbors: int | None = Field(default=None, ge=0, le=5)
    # A saved scope to search (a knowledge base), ANDed with ``scope`` and the filters below.
    knowledge_base_id: str | None = None
    # doc-router's earlier body: {"tag_ids": [...]} or {"tag_ids": {"$in": [...]}}, and the dates.
    metadata_filter: dict | None = None
    upload_date_from: datetime | None = None
    upload_date_to: datetime | None = None

    def has_scope(self) -> bool:
        tags = (self.metadata_filter or {}).get("tag_ids")
        return bool(self.scope or tags or self.upload_date_from or self.upload_date_to)

    def resolved_scope(self) -> Scope:
        """The scope, with ``metadata_filter`` and the dates folded in."""
        data = self.scope.model_dump() if self.scope else {"tag_ids": [], "filter": ScopeFilter().model_dump()}
        data.setdefault("tag_ids", [])
        data.setdefault("filter", ScopeFilter().model_dump())
        tags = (self.metadata_filter or {}).get("tag_ids")
        if isinstance(tags, dict):
            tags = tags.get("$in")
        if tags:
            data["tag_ids"] = [*data["tag_ids"], *(tags if isinstance(tags, list) else [tags])]
        if self.upload_date_from:
            data["filter"]["upload_date_from"] = self.upload_date_from
        if self.upload_date_to:
            data["filter"]["upload_date_to"] = self.upload_date_to
        try:
            return Scope.model_validate(data)
        except ValidationError as e:
            raise HTTPException(status_code=422, detail=e.errors(include_url=False, include_context=False)) from None


class KbSearchResult(BaseModel):
    content: str
    source: str  # the document's name
    document_id: str
    relevance: float | None = None  # null for a neighbouring passage
    chunk_index: int
    is_matched: bool
    page_start: int
    page_end: int
    heading_path: str | None = None
    chunk_type: str
    case_id: str | None = None
    rank: int | None = None  # a match's place, 1 the best; null for a neighbouring passage
    neighbor_of: int | None = None  # a neighbouring passage's match (its rank)
    matched_by: list[str] = []  # a match's branches: "lexical" (its words), "semantic" (its meaning)


class KbSearchResponse(BaseModel):
    results: list[KbSearchResult]
    query: str
    total_count: int
    skip: int
    top_k: int
    coverage: dict


class KbPrepareRequest(KbScopeRequest):
    confirm: bool = False


async def load_knowledge_base(team_id: str, kb_id: str) -> dict:
    kb = (
        await _db().knowledge_bases.find_one({"_id": ObjectId(kb_id), "team_id": team_id})
        if ObjectId.is_valid(str(kb_id))
        else None
    )
    if kb is None:
        raise HTTPException(status_code=404, detail="Knowledge base not found")
    return kb


@knowledge_router.post("/v0/teams/{team_id}/knowledge/search", response_model=KbSearchResponse)
async def search_knowledge(team_id: str, request: KbSearchRequest, current_user: User = Depends(require_team_documents_read)):
    scopes: list[Scope] = []
    if request.knowledge_base_id:
        scopes.append(scope_of((await load_knowledge_base(team_id, request.knowledge_base_id)).get("scope")))
    if request.has_scope() or not scopes:
        scopes.append(request.resolved_scope())  # 422 when there is nothing at all
    return await run_search(team_id, scopes, request)


async def run_search(team_id: str, scope: Scope | list[Scope], request: KbSearchRequest) -> KbSearchResponse:
    """Search the scope (one, or several ANDed: a knowledge base's and the request's)."""
    client = _client()
    cfg = await team_kb_config(client, team_id)
    try:
        docs = await check_scope_size(client, team_id, scope, cfg)
    except ScopeTooLarge as e:
        raise HTTPException(status_code=400, detail=str(e)) from None
    neighbors = cfg.coalesce_neighbors if request.coalesce_neighbors is None else request.coalesce_neighbors
    try:
        hits = await search(
            client, team_id, scope, request.query, cfg,
            top_k=request.top_k, skip=request.skip, neighbors=neighbors, docs=docs,
        )
    except EmbeddingError as e:
        raise HTTPException(status_code=400, detail=str(e)) from None
    except ad.payments.SPUCreditException:
        raise
    except Exception as e:
        logger.error(f"{team_id}: knowledge search failed: {e}")
        raise HTTPException(status_code=502, detail=f"The search failed: {e}") from None
    await mark_used(client, sorted({h.document_id for h in hits}))
    found = await coverage(client, team_id, scope, cfg, docs)
    return KbSearchResponse(
        results=[
            KbSearchResult(
                content=h.content,
                source=h.document_name,
                document_id=h.document_id,
                relevance=h.relevance,
                chunk_index=h.chunk_index,
                is_matched=h.is_matched,
                page_start=h.page_start,
                page_end=h.page_end,
                heading_path=h.heading_path,
                chunk_type=h.chunk_type,
                case_id=h.case_id,
                rank=h.rank,
                neighbor_of=h.neighbor_of,
                matched_by=list(h.matched_by),
            )
            for h in hits
        ],
        query=request.query,
        total_count=len(hits),
        skip=request.skip,
        top_k=request.top_k,
        coverage=found,
    )


@knowledge_router.post("/v0/teams/{team_id}/knowledge/coverage")
async def scope_coverage(team_id: str, request: KbScopeRequest, current_user: User = Depends(require_team_documents_read)):
    """How much of the scope is indexed, being indexed or not, and the OCR a preparation would run.
    A scope larger than the team's page limit is answered all the same (with the limit beside it):
    the screen shows its size while the user narrows it."""
    client = _client()
    return await coverage(client, team_id, request.scope, await team_kb_config(client, team_id))


@knowledge_router.post("/v0/teams/{team_id}/knowledge/prepare")
async def prepare_scope(team_id: str, request: KbPrepareRequest, current_user: User = Depends(require_team_runs_execute)):
    """Queue the index of what the scope is missing. ``status``: ``queued``, ``ready`` (nothing to do),
    or ``confirmation_required`` (the OCR is more than ``auto_ocr_pages``: nothing is queued until
    the same request has ``confirm``)."""
    client = _client()
    try:
        return await prepare(client, team_id, request.scope, await team_kb_config(client, team_id), confirm=request.confirm)
    except ScopeTooLarge as e:
        raise HTTPException(status_code=400, detail=str(e)) from None


# -- kept tags ------------------------------------------------------------------------------------


class KeptTagsUpdate(BaseModel):
    kept_tags: list[KeptTag] = Field(max_length=100)
    # The kept documents that have no OCR yet are OCR'd: above ``auto_ocr_pages`` of it, nothing is
    # saved until the same request is sent with ``confirm``.
    confirm: bool = False


class KeptTagPreview(BaseModel):
    tag_id: str
    page_limit: int | None = Field(default=None, ge=1, le=1_000_000)


@knowledge_router.get("/v0/teams/{team_id}/knowledge/kept-tags")
async def get_kept_tags(team_id: str, current_user: User = Depends(require_team_config_read)):
    """Each kept tag's documents and pages (tagged, kept indexed, waiting), and the total."""
    client = _client()
    return await kept_summary(client, team_id, await team_kb_config(client, team_id))


@knowledge_router.post("/v0/teams/{team_id}/knowledge/kept-tags/preview")
async def preview_kept_tag(team_id: str, request: KeptTagPreview, current_user: User = Depends(require_team_config_read)):
    """What keeping a tag with a page limit would do: documents kept and waiting, and the OCR pages
    (the settings page shows it before saving)."""
    if not ObjectId.is_valid(request.tag_id):
        raise HTTPException(status_code=404, detail="Tag not found")
    client = _client()
    cfg = await team_kb_config(client, team_id)
    if await validate_kept_tags(client, team_id, [KeptTag(tag_id=request.tag_id)]):
        raise HTTPException(status_code=404, detail="Tag not found")
    limit = request.page_limit or cfg.kept_tag_page_limit
    if limit > cfg.kept_total_page_limit:
        raise HTTPException(status_code=400, detail="A kept tag's page limit cannot exceed the total's")
    return await preview(client, team_id, request.tag_id, limit, cfg)


@knowledge_router.put("/v0/teams/{team_id}/knowledge/kept-tags")
async def put_kept_tags(team_id: str, request: KeptTagsUpdate, current_user: User = Depends(require_team_admin_capability)):
    """Set the kept tags (the whole list). Their earliest tagged documents that fit their page limits
    are kept indexed, in the background. ``status``: ``saved``, or ``confirmation_required`` (the OCR is
    more than ``auto_ocr_pages``; nothing was saved)."""
    client = _client()
    db = _db()
    team = await db.teams.find_one({"_id": ObjectId(team_id)}, {"kb_config": 1})
    if team is None:
        raise HTTPException(status_code=404, detail="Team not found")
    try:
        stored = apply_kb_config_update(team.get("kb_config"), {"kept_tags": [k.model_dump() for k in request.kept_tags]})
    except ValueError as e:
        raise HTTPException(status_code=400, detail=f"Invalid kept_tags: {e}") from None
    cfg = merge_kb_config(stored)
    unknown = await validate_kept_tags(client, team_id, cfg.kept_tags)
    if unknown:
        raise HTTPException(status_code=400, detail=f"Unknown tag {unknown[0]}")
    ocr_seen: dict[str, int] = {}  # a document with two kept tags is read once
    previews = [await preview(client, team_id, k.tag_id, cfg.limit_for(k), cfg, ocr_seen) for k in cfg.kept_tags]
    ocr_pages = sum(ocr_seen.values())
    if ocr_pages > cfg.auto_ocr_pages and not request.confirm:
        return {"status": "confirmation_required", "ocr_pages": ocr_pages, "auto_ocr_pages": cfg.auto_ocr_pages, "tags": previews}
    await db.teams.update_one({"_id": ObjectId(team_id)}, {"$set": {"kb_config": stored}})
    await rebalance(client, team_id, cfg)
    return {"status": "saved", **await kept_summary(client, team_id, cfg)}
