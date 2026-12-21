"""Chat over a scope: a model that answers from the passages it finds with the
``search_knowledge_base`` tool (the knowledge base plan; delta's ``app/kb_chat.py``).

Stateless: the caller sends the earlier turns with each request and the server keeps nothing. Chat
never reads documents (no OCR): it searches what is indexed, and its last event says what is
searchable. ``plan_chat`` checks everything that can be refused before an answer starts (the model,
the scope's size), so those are errors before streaming; ``chat_events`` then yields the answer:

* ``{"chunk": "...", "done": false}``: text of the answer;
* ``{"type": "tool_call", "tool_name", "arguments", "iteration", "done": false}`` and
  ``{"type": "tool_result", "tool_name", "iteration", "passages", "sources", "done": false}``
  around each search;
* ``{"done": true, "model", "sources": [...], "coverage": {...}, "usage": {...}}`` last;
* ``{"error": "...", "done": true}`` when it fails part-way.
"""

from __future__ import annotations

import json
import logging
from collections.abc import AsyncIterator, Sequence
from dataclasses import dataclass
from typing import Any

import litellm

import analytiq_data as ad

from .config import KbConfig
from .index import team_kb_config
from .scope import Scope
from .service import check_scope_size, coverage, mark_used, search
from .tool import MAX_ROUNDS, TOOL_NAME, TOP_K_DEFAULT, TOP_K_MAX, SourceBook, format_passages, system_prompt, tool_definition

logger = logging.getLogger(__name__)


class ChatRefused(ValueError):
    """The chat cannot start (an HTTP 400 for the routes)."""


@dataclass
class ChatPlan:
    team_id: str
    scopes: list[Scope]
    model: str
    api_key: str | None
    cfg: KbConfig
    system: str
    coverage: dict


def _coverage_note(found: dict) -> str:
    docs = found["documents"]
    searchable = docs["indexed"] + docs["skipped"]
    if docs["total"] == 0:
        return "No documents are in scope."
    if searchable == docs["total"]:
        return ""
    return (
        f"Only {searchable} of {docs['total']} documents in scope can be searched yet, so the"
        " passages may not cover everything; say so if it matters to the answer."
    )


async def plan_chat(
    analytiq_client,
    team_id: str,
    scopes: Sequence[Scope],
    *,
    model: str | None,
    kb_model: str | None = None,
    kb_prompt: str | None = None,
) -> ChatPlan:
    """Choose and check the model and the scope; ``ChatRefused`` for what cannot be answered."""
    cfg = await team_kb_config(analytiq_client, team_id)
    from .service import ScopeTooLarge

    try:
        docs = await check_scope_size(analytiq_client, team_id, scopes, cfg)
    except ScopeTooLarge as e:
        raise ChatRefused(str(e)) from None
    chosen = model or kb_model or cfg.chat_model
    if not chosen:
        enabled = await ad.llm.enabled_chat_models(team_id)
        if not enabled:
            raise ChatRefused("No chat model is enabled (System > LLM)")
        chosen = enabled[0]
    if not ad.llm.is_chat_model(chosen):
        raise ChatRefused(f"{chosen} is not a chat model")
    if chosen not in await ad.llm.enabled_models(team_id):
        raise ChatRefused(f"{chosen} is not enabled (System > LLM)")
    if not litellm.supports_function_calling(model=chosen):
        raise ChatRefused(f"{chosen} does not support function calling: choose another model")
    provider = ad.llm.get_llm_model_provider(chosen)
    api_key = await ad.llm.get_llm_key(analytiq_client, provider) if provider else None
    found = await coverage(analytiq_client, team_id, scopes, cfg, docs)
    return ChatPlan(
        team_id=team_id,
        scopes=list(scopes),
        model=chosen,
        api_key=api_key,
        cfg=cfg,
        system=system_prompt(coverage_note=_coverage_note(found), extra=kb_prompt),
        coverage=found,
    )


async def _record_spus(team_id: str, model: str, usage: Any) -> None:
    """Meter one model call, as the agent does (never fails the answer)."""
    try:
        prompt_tokens = int(getattr(usage, "prompt_tokens", 0) or 0)
        completion_tokens = int(getattr(usage, "completion_tokens", 0) or 0)
        try:
            prompt_cost, completion_cost = litellm.cost_per_token(
                model=model, prompt_tokens=prompt_tokens, completion_tokens=completion_tokens
            )
            cost = float(prompt_cost + completion_cost)
        except Exception:
            cost = 0.0
        await ad.payments.record_spu_usage(
            team_id,
            ad.payments.compute_spu_to_charge(cost),
            llm_provider=ad.llm.get_llm_model_provider(model),
            llm_model=model,
            prompt_tokens=prompt_tokens,
            completion_tokens=completion_tokens,
            total_tokens=prompt_tokens + completion_tokens,
            actual_cost=cost,
            operation="kb_chat",
        )
    except Exception as e:
        logger.error(f"{team_id}: could not record the SPU usage of a chat call ({model}): {e}")


async def _round(analytiq_client, plan: ChatPlan, messages: list[dict[str, Any]], *, tools) -> AsyncIterator[dict[str, Any]]:
    """One model call, streamed: its text as ``chunk`` events, then one ``_end`` event with the
    whole message: the text, the tool calls the model asked for, and the tokens used."""
    await ad.payments.check_spu_limits(plan.team_id, await ad.payments.get_spu_cost(plan.model))
    end: dict[str, Any] = {"_end": True, "text": "", "calls": [], "prompt_tokens": 0, "completion_tokens": 0}
    async for kind, value in ad.llm.agent_completion_stream(
        analytiq_client, plan.model, messages, plan.api_key, tools=tools, tool_choice="auto" if tools else None
    ):
        if kind == "content":
            yield {"chunk": value, "done": False}
        elif kind == "message":
            end["text"] = value.content or ""
            end["calls"] = [
                {"id": c.id or "", "name": c.function.name or "", "arguments": c.function.arguments or ""}
                for c in (value.tool_calls or [])
            ]
        elif kind == "usage":
            end["prompt_tokens"] = int(getattr(value, "prompt_tokens", 0) or 0)
            end["completion_tokens"] = int(getattr(value, "completion_tokens", 0) or 0)
            await _record_spus(plan.team_id, plan.model, value)
    yield end


async def run_tool_call(analytiq_client, plan: ChatPlan, book: SourceBook, call: dict, *, default_top_k: int = TOP_K_DEFAULT) -> tuple[str, dict]:
    """Run one tool call: the text the model reads, and what the screen is told."""
    try:
        args = json.loads(call["arguments"] or "{}")
    except ValueError:
        args = {}
    query = str(args.get("query") or "").strip()
    try:
        top_k = max(1, min(int(args.get("top_k") or default_top_k), TOP_K_MAX))
    except (TypeError, ValueError):
        top_k = default_top_k
    if not query:
        return "The query was empty: say what to look for.", {"query": "", "top_k": top_k}
    hits = await search(
        analytiq_client, plan.team_id, plan.scopes, query, plan.cfg,
        top_k=top_k, skip=0, neighbors=plan.cfg.coalesce_neighbors,
    )
    await mark_used(analytiq_client, sorted({h.document_id for h in hits}))
    content, fresh = format_passages(hits, book)
    return content, {"query": query, "top_k": top_k, "passages": len(hits), "sources": fresh}


async def chat_events(analytiq_client, plan: ChatPlan, messages: list[dict[str, Any]]) -> AsyncIterator[dict[str, Any]]:
    """The answer as events (module docstring). The model may search up to ``MAX_ROUNDS`` times;
    the round after that is made without the tool, so it must answer."""
    book = SourceBook()
    history: list[dict[str, Any]] = [{"role": "system", "content": plan.system}, *messages]
    prompt_tokens = completion_tokens = 0
    try:
        for round_no in range(1, MAX_ROUNDS + 2):
            tools = [tool_definition()] if round_no <= MAX_ROUNDS else None
            end: dict[str, Any] = {}
            async for event in _round(analytiq_client, plan, history, tools=tools):
                if event.get("_end"):
                    end = event
                else:
                    yield event
            prompt_tokens += end["prompt_tokens"]
            completion_tokens += end["completion_tokens"]
            if not end["calls"] or tools is None:
                break
            history.append(
                {
                    "role": "assistant",
                    "content": end["text"] or None,
                    "tool_calls": [
                        {
                            "id": c["id"] or f"call_{round_no}_{i}",
                            "type": "function",
                            "function": {"name": c["name"], "arguments": c["arguments"] or "{}"},
                        }
                        for i, c in enumerate(end["calls"])
                    ],
                }
            )
            for i, call in enumerate(end["calls"]):
                call_id = call["id"] or f"call_{round_no}_{i}"
                if call["name"] != TOOL_NAME:
                    history.append({"role": "tool", "tool_call_id": call_id, "content": "Unknown tool."})
                    continue
                content, told = await run_tool_call(analytiq_client, plan, book, call)
                yield {
                    "type": "tool_call",
                    "tool_name": TOOL_NAME,
                    "arguments": {"query": told["query"], "top_k": told["top_k"]},
                    "iteration": round_no,
                    "done": False,
                }
                yield {
                    "type": "tool_result",
                    "tool_name": TOOL_NAME,
                    "iteration": round_no,
                    "passages": told.get("passages", 0),
                    "sources": told.get("sources", []),
                    "done": False,
                }
                history.append({"role": "tool", "tool_call_id": call_id, "content": content})
        yield {
            "done": True,
            "model": plan.model,
            "sources": [s.as_dict() for s in book.sources],
            "coverage": plan.coverage,
            "usage": {"prompt_tokens": prompt_tokens, "completion_tokens": completion_tokens},
        }
    except Exception as e:  # the stream has begun: the error is an event, not a status
        logger.error(f"{plan.team_id}: chat failed: {e}")
        yield {"error": str(e), "done": True}
