"""Prompts that use the knowledge base (the knowledge base plan; delta's ``app/kb_prompt.py``).

A prompt version's ``knowledge`` names what the model may search while it reads a document: one
knowledge base (a prompt never carries filters of its own), optionally only its documents in the
document's case (the document alone when it has none). The ``llm`` job calls ``gather`` before the
model answers:

1. ``resolve_scopes`` turns the setting into scopes (ANDed);
2. ``prepare_scopes`` indexes what is missing, within the team's ``auto_ocr_pages`` (a job cannot ask
   the user: above it the run fails and says how many pages it would OCR);
3. the model gets the ``search_knowledge_base`` tool over those scopes and searches, up to
   ``max_rounds`` times (non-streaming, no ``response_format``: structured output and tools do not
   mix on every provider);
4. what it found is returned as numbered sources; the job gives them to the final, structured call as
   plain text.

A model without function calling runs without the tool, and the result says so.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass, field
from typing import Any

import litellm
from bson import ObjectId
from pydantic import BaseModel, ConfigDict, Field

from .chat import ChatPlan, run_tool_call
from .index import get_chunks, needs_index, team_kb_config
from .scope import Scope, scope_of
from .service import ScopeTooLarge, _not_ready, _rows, check_scope_size, coverage
from .tool import GATHER_PROMPT, MAX_ROUNDS, PASSAGES_INTRO, TOOL_NAME, SourceBook, format_sources, tool_definition

logger = logging.getLogger(__name__)

KNOWLEDGE_TOP_K = 5


class KnowledgeConfig(BaseModel):
    """What the model may search while it reads a document or a case: one knowledge base. With
    ``same_case``, only its documents in the document's case (a document with no case searches only
    itself). ``top_k`` is the passages a search returns by default; ``max_rounds`` is how many
    searches the model may make (default 4)."""

    model_config = ConfigDict(extra="forbid")

    knowledge_base_id: str | None = Field(default=None, min_length=1)
    same_case: bool = False
    top_k: int = Field(default=5, ge=1, le=10)
    max_rounds: int | None = Field(default=None, ge=1, le=12)


class KnowledgeUnavailable(RuntimeError):
    """The prompt's knowledge cannot be searched, and retrying will not change that."""


@dataclass
class Gathered:
    """What a run found: the sources (numbered), the searches made, a note when the knowledge was not
    used in full, and what the searching calls cost."""

    sources: list[dict[str, Any]] = field(default_factory=list)
    queries: list[dict[str, Any]] = field(default_factory=list)
    notes: list[str] = field(default_factory=list)
    prompt_tokens: int = 0
    completion_tokens: int = 0
    cost: float = 0.0

    def as_json(self) -> dict[str, Any]:
        return {"queries": self.queries, "sources": self.sources, "notes": self.notes}

    def passages_message(self) -> dict[str, Any] | None:
        """The sources as a message for the final, structured call; None when nothing was found."""
        if not self.sources:
            return None
        from .tool import Source

        text = format_sources([Source(**s) for s in self.sources])
        return {"role": "user", "content": f"{PASSAGES_INTRO}\n\n{text}"}


async def load_knowledge_base(analytiq_client, team_id: str, kb_id: str) -> dict | None:
    if not ObjectId.is_valid(str(kb_id)):
        return None
    db = analytiq_client.mongodb_async[analytiq_client.env]
    return await db.knowledge_bases.find_one({"_id": ObjectId(kb_id), "team_id": team_id})


async def resolve_scopes(analytiq_client, team_id: str, knowledge: dict, *, doc_id: str, case_id: str | None) -> list[Scope]:
    """The scopes a prompt's ``knowledge`` stands for, for one document (ANDed when searched)."""
    kb = await load_knowledge_base(analytiq_client, team_id, str(knowledge.get("knowledge_base_id")))
    if kb is None:
        raise KnowledgeUnavailable("The knowledge base this prompt uses no longer exists: edit the prompt")
    scopes = [scope_of(kb.get("scope"))]
    if knowledge.get("same_case"):
        scopes.append(Scope(case_ids=[case_id]) if case_id else Scope(doc_ids=[doc_id]))
    return scopes


async def prepare_scopes(analytiq_client, team_id: str, scopes: list[Scope]) -> list[str]:
    """Index the scopes' documents that are not indexed, in this job. Returns notes for what could
    not be searched. ``KnowledgeUnavailable`` when the scope is too large, or needs more OCR than
    ``auto_ocr_pages`` allows."""
    cfg = await team_kb_config(analytiq_client, team_id)
    try:
        docs = await check_scope_size(analytiq_client, team_id, scopes, cfg)
    except ScopeTooLarge as e:
        raise KnowledgeUnavailable(str(e)) from None
    found = await coverage(analytiq_client, team_id, scopes, cfg, docs)
    if found["ocr"]["pages"] > cfg.auto_ocr_pages:
        raise KnowledgeUnavailable(
            f"The knowledge needs OCR of {found['ocr']['pages']:,} pages before it can be searched, more"
            f" than the {cfg.auto_ocr_pages:,} a run may start. Prepare it on the Search page first, or"
            " raise the limit (Settings, Knowledge base)."
        )
    rows = await _rows(analytiq_client, [str(d["_id"]) for d in docs])
    notes: list[str] = []
    failed = 0
    for doc in docs:
        doc_id = str(doc["_id"])
        row = rows.get(doc_id)
        if _not_ready(doc) or (row and row.get("completed_at") is not None):
            continue
        try:
            await get_chunks(analytiq_client, team_id, doc_id)
        except Exception as e:  # one document's failure does not stop the others
            failed += 1
            logger.warning(f"{team_id}/{doc_id}: could not index for a prompt's knowledge: {e}")
    if failed:
        notes.append(f"{failed} document(s) could not be indexed, so they were not searched.")
    if found["documents"]["not_ready"]:
        notes.append(f"{found['documents']['not_ready']} document(s) are still being converted and were not searched.")
    return notes


async def gather(
    analytiq_client,
    team_id: str,
    knowledge: dict,
    *,
    model: str,
    api_key: str | None,
    messages: list[dict[str, Any]],
    scopes: list[Scope],
) -> Gathered:
    """Let the model search the knowledge for what the instruction needs. ``messages`` is the run's
    own messages (the instruction and the document); nothing in them is changed."""
    from analytiq_data.llm.llm import _litellm_acompletion_with_retry

    found = Gathered()
    if not litellm.supports_function_calling(model=model):
        found.notes.append(f"{model} does not support function calling, so it ran without the knowledge base.")
        return found
    found.notes += await prepare_scopes(analytiq_client, team_id, scopes)
    cfg = await team_kb_config(analytiq_client, team_id)
    plan = ChatPlan(team_id=team_id, scopes=scopes, model=model, api_key=api_key, cfg=cfg, system="", coverage={})
    top_k = int(knowledge.get("top_k") or KNOWLEDGE_TOP_K)
    book = SourceBook()
    first = messages[0]
    if first.get("role") == "system" and isinstance(first.get("content"), str):
        history = [{**first, "content": f"{first['content']}\n\n{GATHER_PROMPT}"}, *messages[1:]]
    else:
        history = [{"role": "system", "content": GATHER_PROMPT}, *messages]
    for _ in range(int(knowledge.get("max_rounds") or MAX_ROUNDS)):
        response = await _litellm_acompletion_with_retry(
            analytiq_client, model=model, messages=history, api_key=api_key, tools=[tool_definition()], tool_choice="auto"
        )
        usage = getattr(response, "usage", None)
        if usage:
            found.prompt_tokens += int(getattr(usage, "prompt_tokens", 0) or 0)
            found.completion_tokens += int(getattr(usage, "completion_tokens", 0) or 0)
            try:
                found.cost += float(litellm.completion_cost(completion_response=response) or 0.0)
            except Exception:
                pass
        message = response.choices[0].message
        calls = [
            {"id": c.id or f"call_{i}", "name": c.function.name or "", "arguments": c.function.arguments or "{}"}
            for i, c in enumerate(getattr(message, "tool_calls", None) or [])
        ]
        if not calls:
            break
        history.append(
            {
                "role": "assistant",
                "content": getattr(message, "content", None) or None,
                "tool_calls": [
                    {"id": c["id"], "type": "function", "function": {"name": c["name"], "arguments": c["arguments"]}}
                    for c in calls
                ],
            }
        )
        for call in calls:
            if call["name"] != TOOL_NAME:
                history.append({"role": "tool", "tool_call_id": call["id"], "content": "Unknown tool."})
                continue
            content, told = await run_tool_call(analytiq_client, plan, book, call, default_top_k=top_k)
            found.queries.append({"query": told["query"], "top_k": told["top_k"], "passages": told.get("passages", 0)})
            history.append({"role": "tool", "tool_call_id": call["id"], "content": content})
    found.sources = [s.as_dict() for s in book.sources]
    return found
