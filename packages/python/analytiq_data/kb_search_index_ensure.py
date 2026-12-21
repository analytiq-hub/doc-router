"""
Ensure the MongoDB Search indexes of the teams' passage collections (vector + lexical).

``ensure_team_kb_search_indexes`` creates what is missing on ``kb_chunks_<team_id>`` and rebuilds
the vector index when the team's embedding model has another width (a model change). The schema
migrations call ``ensure_all_kb_search_indexes`` on every run (a restored dump has the data but not
the search indexes). Skips cleanly when the cluster does not support search index commands.
"""

from __future__ import annotations

import logging
from typing import Any, Dict, Literal, Optional

from motor.motor_asyncio import AsyncIOMotorDatabase

from analytiq_data.kb_search_indexes import (
    KB_CHUNKS_PREFIX,
    KB_LEXICAL_INDEX_NAME,
    KB_VECTOR_INDEX_NAME,
    kb_chunks_collection,
    kb_lexical_search_index_definition,
    kb_vector_search_index_definition,
)

logger = logging.getLogger(__name__)

EnsureKbSearchIndexOutcome = Literal["ok", "created", "updated", "skipped_unsupported"]

# Errors when mongod has no search coordinator / mongot (plain Community without search).
_SEARCH_UNSUPPORTED_HINTS = (
    "command not found",
    "no such command",
    "unrecognized command",
    "not authorized on",
    "search index management",
    "does not support",
    "not supported",
    "unknown command",
)


def is_kb_search_index_command_unsupported(exc: BaseException) -> bool:
    msg = str(exc).lower()
    return any(hint in msg for hint in _SEARCH_UNSUPPORTED_HINTS)


async def list_kb_search_indexes(db: AsyncIOMotorDatabase, collection_name: str) -> Optional[Dict[str, Any]]:
    """The collection's search indexes by name (their latest definitions), or ``None`` when search
    index commands are unavailable."""
    try:
        result = await db.command({"listSearchIndexes": collection_name})
    except Exception as e:
        if is_kb_search_index_command_unsupported(e):
            return None
        if "ns does not exist" in str(e).lower() or "namespacenotfound" in str(e).lower():
            return {}
        raise
    found: Dict[str, Any] = {}
    for ix in result.get("cursor", {}).get("firstBatch") or []:
        if ix.get("name"):
            found[ix["name"]] = ix.get("latestDefinition") or ix.get("definition") or {}
    return found


def _vector_width(definition: Dict[str, Any]) -> Optional[int]:
    for field in definition.get("fields") or []:
        if field.get("type") == "vector":
            return field.get("numDimensions")
    return None


async def ensure_team_kb_search_indexes(
    db: AsyncIOMotorDatabase, team_id: str, width: int
) -> EnsureKbSearchIndexOutcome:
    """Create the team's passage collection and its search indexes if missing; rebuild the vector
    index at ``width`` when it has another."""
    name = kb_chunks_collection(team_id)
    if name not in await db.list_collection_names():
        await db.create_collection(name)
    existing = await list_kb_search_indexes(db, name)
    if existing is None:
        return "skipped_unsupported"
    outcome: EnsureKbSearchIndexOutcome = "ok"
    vector = kb_vector_search_index_definition(width)
    missing = []
    if KB_VECTOR_INDEX_NAME not in existing:
        missing.append(vector)
    elif _vector_width(existing[KB_VECTOR_INDEX_NAME]) != width:
        try:
            await db.command({"updateSearchIndex": name, "name": KB_VECTOR_INDEX_NAME, "definition": vector["definition"]})
        except Exception as e:  # some builds refuse to update a vector index: drop and create it
            logger.info(f"updateSearchIndex {KB_VECTOR_INDEX_NAME} on {name} not accepted, recreating it: {str(e)[:120]}")
            await db.command({"dropSearchIndex": name, "name": KB_VECTOR_INDEX_NAME})
            missing.append(vector)
        logger.info(f"{name}: vector index width set to {width}")
        outcome = "updated"
    if KB_LEXICAL_INDEX_NAME not in existing:
        missing.append(kb_lexical_search_index_definition())
    if missing:
        try:
            await db.command({"createSearchIndexes": name, "indexes": missing})
        except Exception as e:
            if is_kb_search_index_command_unsupported(e):
                return "skipped_unsupported"
            if "already exists" not in str(e).lower() and "duplicate" not in str(e).lower():
                raise
        logger.info(f"{name}: created search index(es) {[ix['name'] for ix in missing]}")
        outcome = "created" if outcome == "ok" else outcome
    return outcome


async def ensure_all_kb_search_indexes(db: AsyncIOMotorDatabase) -> Dict[str, int]:
    """Ensure the search indexes of every team's passage collection, at its model's width."""
    from analytiq_data.kb.config import merge_kb_config
    from analytiq_data.kb.models import EMBEDDING_MODELS

    summary: Dict[str, int] = {"ok": 0, "created": 0, "updated": 0, "skipped_unsupported": 0, "collections_checked": 0}
    for name in sorted(await db.list_collection_names()):
        if not name.startswith(KB_CHUNKS_PREFIX):
            continue
        team_id = name[len(KB_CHUNKS_PREFIX):]
        team = await db.teams.find_one({"_id": _object_id(team_id)}, {"kb_config": 1})
        if team is None:
            continue
        model = EMBEDDING_MODELS.get(merge_kb_config(team.get("kb_config")).embedding_model)
        if model is None:
            continue
        summary["collections_checked"] += 1
        outcome = await ensure_team_kb_search_indexes(db, team_id, model.width)
        summary[outcome] += 1
        if outcome == "skipped_unsupported":
            logger.info("MongoDB Search index commands unavailable; skipping KB search index ensure")
            break
    return summary


def _object_id(value: str):
    from bson import ObjectId

    return ObjectId(value) if ObjectId.is_valid(value) else value
