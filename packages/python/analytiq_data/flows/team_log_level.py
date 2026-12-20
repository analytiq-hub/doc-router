"""Team flow execution log level (``teams.flow_log_level``)."""

from __future__ import annotations

from typing import Any, Literal

from bson import ObjectId

FlowLogLevel = Literal["ERROR", "INFO", "TRACE"]

DEFAULT_FLOW_LOG_LEVEL: FlowLogLevel = "ERROR"
_VALID: frozenset[str] = frozenset({"ERROR", "INFO", "TRACE"})

# Map trace event levels → numeric rank (lower = more severe).
_EVENT_RANK: dict[str, int] = {
    "error": 0,
    "warn": 1,
    "info": 2,
    "debug": 3,
}

# Max event rank stored per team setting (inclusive).
_TEAM_MAX_EVENT_RANK: dict[str, int] = {
    "ERROR": 0,
    "INFO": 2,
    "TRACE": 3,
}


def normalize_flow_log_level(value: Any) -> FlowLogLevel:
    if isinstance(value, str):
        upper = value.strip().upper()
        if upper in _VALID:
            return upper  # type: ignore[return-value]
    return DEFAULT_FLOW_LOG_LEVEL


def flow_log_level_includes(team_level: Any, event_level: str) -> bool:
    """Return whether ``event_level`` should be recorded for this team setting."""

    team = normalize_flow_log_level(team_level)
    ev = (event_level or "info").lower()
    rank = _EVENT_RANK.get(ev, 2)
    return rank <= _TEAM_MAX_EVENT_RANK[team]


async def fetch_team_flow_log_level(db, team_id: str) -> FlowLogLevel:
    try:
        oid = ObjectId(team_id)
    except Exception:
        return DEFAULT_FLOW_LOG_LEVEL
    doc = await db.teams.find_one({"_id": oid}, {"flow_log_level": 1})
    if not doc:
        return DEFAULT_FLOW_LOG_LEVEL
    return normalize_flow_log_level(doc.get("flow_log_level"))
