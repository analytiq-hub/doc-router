"""A search's scope: which documents it covers (the knowledge base plan, 4; delta's
``analytiq_data/kb/scope.py``, the same model).

Every part is optional and at least one is given; the parts are ANDed. ``scope_filter`` turns one
scope, or several ANDed (a knowledge base's and the request's own), into a ``docs`` query. A
metadata key is validated (letters, digits and ``_ - : /`` and spaces, no ``.`` or ``$``), so it can
name a field path; values are compared as given, never interpolated into an operator.

Differences from delta: ids are MongoDB ids (a case is its ``case_id``, any string), metadata keys cannot contain
a dot (a MongoDB path separator), and there is no ``filter.source`` (no connectors).
"""

from __future__ import annotations

import re
from collections.abc import Sequence
from datetime import datetime
from typing import Any, Literal

from bson import ObjectId
from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

MAX_ITEMS = 1000
MAX_METADATA_KEYS = 20
_KEY = re.compile(r"^[\w\- :/]{1,100}$")


class ScopeError(ValueError):
    """The scope is not valid."""


class Range(BaseModel):
    """A range on a metadata value: numbers compare as numbers, text as text (ISO dates sort)."""

    model_config = ConfigDict(extra="forbid")

    gte: str | int | float | None = None
    gt: str | int | float | None = None
    lte: str | int | float | None = None
    lt: str | int | float | None = None

    @model_validator(mode="after")
    def _one_bound(self) -> Range:
        bounds = [v for v in (self.gte, self.gt, self.lte, self.lt) if v is not None]
        if not bounds:
            raise ValueError("a range needs gte, gt, lte or lt")
        kinds = {isinstance(v, str) for v in bounds}
        if len(kinds) > 1:
            raise ValueError("the bounds of a range must all be numbers or all be text")
        return self


MetadataSpec = dict[str, str | Range]


def _check_metadata(spec: MetadataSpec) -> MetadataSpec:
    if len(spec) > MAX_METADATA_KEYS:
        raise ValueError(f"at most {MAX_METADATA_KEYS} metadata keys")
    for key in spec:
        if not _KEY.match(key):
            raise ValueError(f"invalid metadata key {key!r}")
    return spec


def _check_ids(values: list[str]) -> list[str]:
    for v in values:
        if not ObjectId.is_valid(v):
            raise ValueError(f"{v!r} is not an id")
    return values


class ScopeFilter(BaseModel):
    model_config = ConfigDict(extra="forbid")

    metadata: MetadataSpec = Field(default_factory=dict)
    case_metadata: MetadataSpec = Field(default_factory=dict)
    upload_date_from: datetime | None = None
    upload_date_to: datetime | None = None

    @field_validator("metadata", "case_metadata")
    @classmethod
    def _keys(cls, spec: MetadataSpec) -> MetadataSpec:
        return _check_metadata(spec)

    def is_empty(self) -> bool:
        return not (self.metadata or self.case_metadata or self.upload_date_from or self.upload_date_to)


class Scope(BaseModel):
    model_config = ConfigDict(extra="forbid")

    tag_ids: list[str] = Field(default_factory=list, max_length=MAX_ITEMS)
    tag_match: Literal["any", "all"] = "any"
    case_ids: list[str] = Field(default_factory=list, max_length=MAX_ITEMS)
    doc_ids: list[str] = Field(default_factory=list, max_length=MAX_ITEMS)
    filter: ScopeFilter = Field(default_factory=ScopeFilter)

    @field_validator("tag_ids", "doc_ids")
    @classmethod
    def _ids(cls, v: list[str]) -> list[str]:
        return _check_ids(v)

    @field_validator("case_ids")
    @classmethod
    def _case_ids(cls, v: list[str]) -> list[str]:
        """A case is named by its ``case_id`` (the server's id, or one given at creation)."""
        for case_id in v:
            if not isinstance(case_id, str) or not case_id.strip() or len(case_id) > 200:
                raise ValueError(f"{case_id!r} is not a case id")
        return v

    @model_validator(mode="after")
    def _not_empty(self) -> Scope:
        if not (self.tag_ids or self.case_ids or self.doc_ids or not self.filter.is_empty()):
            raise ValueError("a scope needs tag_ids, case_ids, doc_ids or a filter")
        return self


def _numeric(path: str) -> dict[str, Any]:
    """The field as a number, or null when it is not one ("12.5" counts, as in delta)."""
    return {"$convert": {"input": f"${path}", "to": "double", "onError": None, "onNull": None}}


def _metadata_conditions(field: str, spec: MetadataSpec) -> list[dict[str, Any]]:
    """Conditions on a metadata object: equality, and ranges (numbers as numbers, text as text)."""
    conditions: list[dict[str, Any]] = []
    for key, value in spec.items():
        path = f"{field}.{key}"
        if isinstance(value, str):
            conditions.append({path: value})
            continue
        bounds = {op: getattr(value, op) for op in ("gte", "gt", "lte", "lt") if getattr(value, op) is not None}
        if all(isinstance(b, str) for b in bounds.values()):
            conditions.append({path: {f"${op}": b for op, b in bounds.items()}})
        else:
            number = _numeric(path)
            checks = [{"$ne": [number, None]}] + [{f"${op}": [number, float(b)]} for op, b in bounds.items()]
            conditions.append({"$expr": {"$and": checks}})
    return conditions


async def _case_ids_matching(db, team_id: str, spec: MetadataSpec) -> list[str]:
    query = {"team_id": team_id, "$and": _metadata_conditions("metadata", spec)}
    return [c["case_id"] async for c in db.cases.find(query, {"case_id": 1}) if c.get("case_id")]


async def _one(db, team_id: str, scope: Scope) -> list[dict[str, Any]]:
    conditions: list[dict[str, Any]] = []
    if scope.doc_ids:
        conditions.append({"_id": {"$in": [ObjectId(d) for d in scope.doc_ids]}})
    if scope.case_ids:
        conditions.append({"case_id": {"$in": list(scope.case_ids)}})
    if scope.tag_ids:
        op = "$all" if scope.tag_match == "all" else "$in"
        conditions.append({"tag_ids": {op: list(dict.fromkeys(scope.tag_ids))}})
    flt = scope.filter
    conditions += _metadata_conditions("metadata", flt.metadata)
    if flt.case_metadata:
        conditions.append({"case_id": {"$in": await _case_ids_matching(db, team_id, flt.case_metadata)}})
    if flt.upload_date_from or flt.upload_date_to:
        dates: dict[str, Any] = {}
        if flt.upload_date_from:
            dates["$gte"] = flt.upload_date_from
        if flt.upload_date_to:
            dates["$lte"] = flt.upload_date_to
        conditions.append({"upload_date": dates})
    return conditions


async def scope_filter(db, team_id: str, scope: Scope | Sequence[Scope]) -> dict[str, Any]:
    """The ``docs`` query of the team's documents in the scope (several scopes are ANDed)."""
    scopes = [scope] if isinstance(scope, Scope) else list(scope)
    conditions: list[dict[str, Any]] = [{"team_id": team_id}]
    for one in scopes:
        conditions += await _one(db, team_id, one)
    return {"$and": conditions}


def scope_of(stored: dict[str, Any] | None) -> Scope:
    """A stored scope (a knowledge base's) as a ``Scope``."""
    return Scope.model_validate(stored or {})
