"""Knowledge bases and chat (docs/knowledge_base_scope_plan.md; delta's ``app/routes/knowledge_bases.py``,
the same paths and shapes).

A knowledge base is a saved scope: a name, a description, a scope, a chat system prompt and a preferred
chat model. Nothing is copied from the documents: using one means searching or chatting with its
scope, over the team's one index. Chat is stateless: ``POST .../knowledge/chat`` takes a scope (or a
knowledge base), ``POST .../knowledge-bases/{kb_id}/chat`` its scope, with the earlier turns in the body.
"""

from __future__ import annotations

import json
import logging
import re
from datetime import UTC, datetime
from typing import Any, Literal

from bson import ObjectId
from fastapi import APIRouter, Depends, HTTPException, Query
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, Field, field_validator

import analytiq_data as ad
from analytiq_data.kb import Scope, ScopeTooLarge
from analytiq_data.kb.chat import ChatRefused, chat_events, plan_chat
from analytiq_data.kb.index import team_kb_config
from analytiq_data.kb.scope import scope_of
from analytiq_data.kb.service import coverage, document_states, prepare, scope_dict, scope_documents
from app.models import User
from app.routes.knowledge import (
    KbScopeDocumentsResponse,
    KbSearchRequest,
    KbSearchResponse,
    check_states,
    load_knowledge_base,
    run_search,
)
from app.team_auth import require_team_config_write, require_team_documents_read, require_team_runs_execute

logger = logging.getLogger(__name__)

knowledge_bases_router = APIRouter(tags=["knowledge-bases"])

MAX_MESSAGES = 50
MAX_CHARS = 100_000


def _client():
    return ad.common.get_analytiq_client()


def _db():
    return ad.common.get_async_db()


# -- the entity -----------------------------------------------------------------------------------


class KnowledgeBaseConfig(BaseModel):
    """A new knowledge base: ``scope``, or ``tag_ids`` as a shorthand for ``scope.tag_ids``."""

    name: str = Field(min_length=1, max_length=200)
    description: str = Field(default="", max_length=2000)
    system_prompt: str | None = Field(default=None, max_length=20_000)
    scope: Scope | None = None
    tag_ids: list[str] = Field(default_factory=list, max_length=1000)
    model: str | None = Field(default=None, max_length=200)

    @field_validator("name")
    @classmethod
    def _name(cls, v: str) -> str:
        v = v.strip()
        if not v:
            raise ValueError("name is required")
        return v

    def resolved_scope(self) -> Scope:
        data = self.scope.model_dump() if self.scope else {}
        data["tag_ids"] = [*data.get("tag_ids", []), *self.tag_ids]
        try:
            return Scope.model_validate(data)
        except ValueError as e:
            raise HTTPException(status_code=422, detail=str(e)) from None


class KnowledgeBaseUpdate(BaseModel):
    name: str | None = Field(default=None, min_length=1, max_length=200)
    description: str | None = Field(default=None, max_length=2000)
    system_prompt: str | None = Field(default=None, max_length=20_000)
    scope: Scope | None = None
    tag_ids: list[str] | None = None
    model: str | None = Field(default=None, max_length=200)


class KnowledgeBase(BaseModel):
    kb_id: str
    id: str
    name: str
    description: str
    system_prompt: str | None
    scope: dict[str, Any]
    tag_ids: list[str]
    model: str | None
    # The scope's documents and pages now (they change as documents come and go).
    document_count: int
    page_count: int
    created_at: datetime
    updated_at: datetime


class ListKnowledgeBasesResponse(BaseModel):
    knowledge_bases: list[KnowledgeBase]
    total_count: int


async def _payload(team_id: str, kb: dict) -> KnowledgeBase:
    scope = scope_of(kb.get("scope"))
    docs = await scope_documents(_client(), team_id, scope)
    return KnowledgeBase(
        kb_id=str(kb["_id"]),
        id=str(kb["_id"]),
        name=kb["name"],
        description=kb.get("description") or "",
        system_prompt=kb.get("system_prompt"),
        scope=scope_dict(scope),
        tag_ids=list(scope.tag_ids),
        model=kb.get("model"),
        document_count=len(docs),
        page_count=sum(int(d.get("page_count") or 1) for d in docs),
        created_at=kb["created_at"],
        updated_at=kb["updated_at"],
    )


async def _check_name(team_id: str, name: str, except_id: ObjectId | None = None) -> None:
    query: dict[str, Any] = {"team_id": team_id, "name": {"$regex": f"^{re.escape(name)}$", "$options": "i"}}
    if except_id is not None:
        query["_id"] = {"$ne": except_id}
    if await _db().knowledge_bases.find_one(query, {"_id": 1}):
        raise HTTPException(status_code=400, detail=f"A knowledge base named '{name}' already exists")


async def _check_tags(team_id: str, scope: Scope) -> None:
    if not scope.tag_ids:
        return
    found = {str(t["_id"]) async for t in _db().tags.find({"team_id": team_id, "_id": {"$in": [ObjectId(t) for t in scope.tag_ids]}}, {"_id": 1})}
    missing = [t for t in scope.tag_ids if t not in found]
    if missing:
        raise HTTPException(status_code=400, detail=f"Unknown tag {missing[0]}")


@knowledge_bases_router.post("/v0/teams/{team_id}/knowledge-bases", response_model=KnowledgeBase)
async def create_knowledge_base(team_id: str, body: KnowledgeBaseConfig, current_user: User = Depends(require_team_config_write)):
    scope = body.resolved_scope()
    await _check_tags(team_id, scope)
    await _check_name(team_id, body.name)
    now = datetime.now(UTC)
    doc = {
        "team_id": team_id,
        "name": body.name,
        "description": body.description,
        "system_prompt": body.system_prompt,
        "scope": scope_dict(scope),
        "model": body.model,
        "created_by": current_user.user_id,
        "created_at": now,
        "updated_at": now,
    }
    result = await _db().knowledge_bases.insert_one(doc)
    doc["_id"] = result.inserted_id
    return await _payload(team_id, doc)


@knowledge_bases_router.get("/v0/teams/{team_id}/knowledge-bases", response_model=ListKnowledgeBasesResponse)
async def list_knowledge_bases(
    team_id: str,
    skip: int = Query(0, ge=0),
    limit: int = Query(10, ge=1, le=1000),
    name_search: str | None = Query(None, description="Names that contain this"),
    current_user: User = Depends(require_team_documents_read),
):
    query: dict[str, Any] = {"team_id": team_id}
    if name_search:
        query["name"] = {"$regex": re.escape(name_search), "$options": "i"}
    total = await _db().knowledge_bases.count_documents(query)
    rows = await (
        _db().knowledge_bases.find(query).collation({"locale": "en", "strength": 2}).sort([("name", 1), ("_id", 1)]).skip(skip).limit(limit)
    ).to_list(None)
    return ListKnowledgeBasesResponse(knowledge_bases=[await _payload(team_id, r) for r in rows], total_count=total)


@knowledge_bases_router.get("/v0/teams/{team_id}/knowledge-bases/{kb_id}", response_model=KnowledgeBase)
async def get_knowledge_base(team_id: str, kb_id: str, current_user: User = Depends(require_team_documents_read)):
    return await _payload(team_id, await load_knowledge_base(team_id, kb_id))


@knowledge_bases_router.put("/v0/teams/{team_id}/knowledge-bases/{kb_id}", response_model=KnowledgeBase)
async def update_knowledge_base(team_id: str, kb_id: str, body: KnowledgeBaseUpdate, current_user: User = Depends(require_team_config_write)):
    kb = await load_knowledge_base(team_id, kb_id)
    sets: dict[str, Any] = {}
    for field in ("name", "description", "system_prompt", "model"):
        if field in body.model_fields_set:
            value = getattr(body, field)
            if field == "name":
                value = (value or "").strip()
                if not value:
                    raise HTTPException(status_code=422, detail="name is required")
                await _check_name(team_id, value, kb["_id"])
            sets[field] = value
    if body.scope is not None or body.tag_ids is not None:
        # ``tag_ids`` is the knowledge base's tags: on an update it replaces them (in the scope sent,
        # or the stored one), it is not added to them.
        base = (body.scope or scope_of(kb.get("scope"))).model_dump()
        if body.tag_ids is not None:
            base["tag_ids"] = body.tag_ids
        try:
            merged = Scope.model_validate(base)
        except ValueError as e:
            raise HTTPException(status_code=422, detail=str(e)) from None
        await _check_tags(team_id, merged)
        sets["scope"] = scope_dict(merged)
    if sets:
        sets["updated_at"] = datetime.now(UTC)
        await _db().knowledge_bases.update_one({"_id": kb["_id"], "team_id": team_id}, {"$set": sets})
    return await _payload(team_id, await load_knowledge_base(team_id, kb_id))


@knowledge_bases_router.delete("/v0/teams/{team_id}/knowledge-bases/{kb_id}")
async def delete_knowledge_base(team_id: str, kb_id: str, current_user: User = Depends(require_team_config_write)):
    """Delete the saved scope; the documents and their index are untouched. Refused while the latest
    version of a prompt uses it (its runs would fail)."""
    db = _db()
    kb = await load_knowledge_base(team_id, kb_id)
    users: list[str] = []
    async for prompt in db.prompts.find({"team_id": team_id}, {"name": 1, "prompt_version": 1}).sort("name", 1):
        latest = await db.prompt_revisions.find_one(
            {"prompt_id": str(prompt["_id"]), "prompt_version": prompt.get("prompt_version")}, {"knowledge": 1}
        )
        if ((latest or {}).get("knowledge") or {}).get("knowledge_base_id") == str(kb["_id"]):
            users.append(prompt["name"])
    if users:
        names = ", ".join(f"'{n}'" for n in users[:3]) + (" and others" if len(users) > 3 else "")
        raise HTTPException(
            status_code=400,
            detail=f"Cannot delete knowledge base '{kb['name']}': the prompt(s) {names} use it. Change them first.",
        )
    await db.knowledge_bases.delete_one({"_id": kb["_id"], "team_id": team_id})
    return {"message": "Knowledge base deleted successfully"}


# -- using one ------------------------------------------------------------------------------------


@knowledge_bases_router.post("/v0/teams/{team_id}/knowledge-bases/{kb_id}/search", response_model=KbSearchResponse)
async def search_knowledge_base(team_id: str, kb_id: str, request: KbSearchRequest, current_user: User = Depends(require_team_documents_read)):
    """Search the knowledge base's scope (and, ANDed, the request's own scope and filters)."""
    scopes = [scope_of((await load_knowledge_base(team_id, kb_id)).get("scope"))]
    if request.has_scope():
        scopes.append(request.resolved_scope())
    return await run_search(team_id, scopes, request)


@knowledge_bases_router.get("/v0/teams/{team_id}/knowledge-bases/{kb_id}/coverage")
async def knowledge_base_coverage(team_id: str, kb_id: str, current_user: User = Depends(require_team_documents_read)):
    kb = await load_knowledge_base(team_id, kb_id)
    client = _client()
    return await coverage(client, team_id, scope_of(kb.get("scope")), await team_kb_config(client, team_id))


@knowledge_bases_router.get(
    "/v0/teams/{team_id}/knowledge-bases/{kb_id}/documents", response_model=KbScopeDocumentsResponse
)
async def knowledge_base_documents(
    team_id: str,
    kb_id: str,
    states: str | None = Query(None, description="Only these states, comma-separated"),
    skip: int = Query(0, ge=0),
    limit: int = Query(50, ge=1, le=500),
    current_user: User = Depends(require_team_documents_read),
):
    """The documents the knowledge base's scope matches now (as ``POST .../knowledge/documents``)."""
    kb = await load_knowledge_base(team_id, kb_id)
    return await document_states(
        _client(), team_id, scope_of(kb.get("scope")), states=check_states([x for x in (states or "").split(",") if x]), skip=skip, limit=limit
    )


class PrepareRequest(BaseModel):
    confirm: bool = False


@knowledge_bases_router.post("/v0/teams/{team_id}/knowledge-bases/{kb_id}/prepare")
async def prepare_knowledge_base(team_id: str, kb_id: str, request: PrepareRequest, current_user: User = Depends(require_team_runs_execute)):
    """Index what the knowledge base's scope is missing (as ``POST .../knowledge/prepare``)."""
    kb = await load_knowledge_base(team_id, kb_id)
    client = _client()
    try:
        return await prepare(client, team_id, scope_of(kb.get("scope")), await team_kb_config(client, team_id), confirm=request.confirm)
    except ScopeTooLarge as e:
        raise HTTPException(status_code=400, detail=str(e)) from None


# -- chat -----------------------------------------------------------------------------------------


class ChatMessage(BaseModel):
    role: Literal["user", "assistant"]
    content: str = Field(max_length=20_000)


class ChatRequest(BaseModel):
    # The whole conversation so far, ending with the new question: the server keeps none of it.
    messages: list[ChatMessage] = Field(min_length=1, max_length=MAX_MESSAGES)
    # The model: this one, else the knowledge base's, the team's chat model, or the first enabled
    # chat model. It must support function calling.
    model: str | None = Field(default=None, max_length=200)
    temperature: float | None = Field(default=None, ge=0, le=2)
    max_tokens: int | None = Field(default=None, ge=1, le=64_000)
    stream: bool = True
    scope: Scope | None = None
    knowledge_base_id: str | None = None  # (the chat route of a scope only)


def _check_messages(request: ChatRequest) -> list[dict[str, str]]:
    if request.messages[-1].role != "user":
        raise HTTPException(status_code=400, detail="The last message must be the user's question")
    if sum(len(m.content) for m in request.messages) > MAX_CHARS:
        raise HTTPException(status_code=400, detail="The conversation is too long: start a new chat")
    return [{"role": m.role, "content": m.content} for m in request.messages]


async def _answer(team_id: str, request: ChatRequest, scopes: list[Scope], *, kb_model=None, kb_prompt=None):
    messages = _check_messages(request)
    client = _client()
    try:
        plan = await plan_chat(client, team_id, scopes, model=request.model, kb_model=kb_model, kb_prompt=kb_prompt)
    except ChatRefused as e:
        raise HTTPException(status_code=400, detail=str(e)) from None
    events = chat_events(client, plan, messages)
    if request.stream:

        async def sse():
            async for event in events:
                yield f"data: {json.dumps(event, default=str)}\n\n"

        return StreamingResponse(sse(), media_type="text/event-stream", headers={"Cache-Control": "no-cache"})
    text_parts: list[str] = []
    calls: list[dict] = []
    results: list[dict] = []
    final: dict[str, Any] = {}
    async for event in events:
        if "chunk" in event:
            text_parts.append(event["chunk"])
        elif event.get("type") == "tool_call":
            calls.append(event)
            text_parts.clear()  # what a model says before it searches is not the answer
        elif event.get("type") == "tool_result":
            results.append(event)
        elif event.get("error"):
            raise HTTPException(status_code=502, detail=f"The chat failed: {event['error']}")
        elif event.get("done"):
            final = event
    return {
        "text": "".join(text_parts),
        "sources": final.get("sources", []),
        "coverage": final.get("coverage", plan.coverage),
        "tool_calls": calls,
        "tool_results": results,
        "usage": final.get("usage", {}),
        "model": plan.model,
    }


@knowledge_bases_router.post("/v0/teams/{team_id}/knowledge/chat")
async def chat_scope(team_id: str, request: ChatRequest, current_user: User = Depends(require_team_documents_read)):
    """Chat over a scope (and/or a knowledge base): the model searches it and answers with numbered
    sources. See ``analytiq_data/kb/chat.py`` for the stream's events."""
    scopes: list[Scope] = []
    kb_model = kb_prompt = None
    if request.knowledge_base_id:
        kb = await load_knowledge_base(team_id, request.knowledge_base_id)
        scopes.append(scope_of(kb.get("scope")))
        kb_model, kb_prompt = kb.get("model"), kb.get("system_prompt")
    if request.scope is not None:
        scopes.append(request.scope)
    if not scopes:
        raise HTTPException(status_code=422, detail="A scope or a knowledge base is needed")
    return await _answer(team_id, request, scopes, kb_model=kb_model, kb_prompt=kb_prompt)


@knowledge_bases_router.post("/v0/teams/{team_id}/knowledge-bases/{kb_id}/chat")
async def chat_knowledge_base(team_id: str, kb_id: str, request: ChatRequest, current_user: User = Depends(require_team_documents_read)):
    """Chat over a knowledge base's scope (and, ANDed, the request's own scope)."""
    kb = await load_knowledge_base(team_id, kb_id)
    scopes = [scope_of(kb.get("scope"))]
    if request.scope is not None:
        scopes.append(request.scope)
    return await _answer(team_id, request, scopes, kb_model=kb.get("model"), kb_prompt=kb.get("system_prompt"))
