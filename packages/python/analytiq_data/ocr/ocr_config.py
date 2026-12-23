"""
Team-level OCR configuration.

``mode`` selects exactly one engine: Textract, native Mistral OCR, LLM OCR, or PyMuPDF
embedded text. See :mod:`analytiq_data.ocr.ocr_runners`.
"""
from __future__ import annotations

import hashlib
import json
import logging
import os
from typing import Any, Literal

import analytiq_data as ad
from bson import ObjectId
from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

logger = logging.getLogger(__name__)

TEXTRACT_FEATURES = frozenset({"LAYOUT", "TABLES", "FORMS", "SIGNATURES"})

OcrMode = Literal["textract", "mistral", "mistral_vertex", "llm", "pymupdf"]

# Legacy export (tests); single-mode config replaces multi-engine order.
OcrEngineId = Literal["textract"]
OCR_ENGINE_RUN_ORDER: tuple[OcrEngineId, ...] = ("textract",)


def textract_spu_cost(feature_types: list[str]) -> int:
    """
    Legacy Textract SPU cost by feature types (pre-unified billing).

    Kept for migrations/tests referencing old behavior.
    """
    fts = set(feature_types)
    if "FORMS" in fts:
        return 4
    if "TABLES" in fts:
        return 2
    return 1


def spu_ocr_for_page_count(n_pages: int) -> int:
    """
    Page-based SPU floor for OCR (alias of :func:`spu_ocr_min_for_page_count`).

    One SPU per :data:`~analytiq_data.payments.spu.SPU_PAGES_PER_UNIT` pages (rounded up).
    Returns 0 when ``n_pages <= 0``. For Textract feature upsizing see
    :func:`textract_spu_and_usd_charge`.
    """

    return ad.payments.spu_ocr_min_for_page_count(n_pages)


def ocr_spu_charge(n_pages: int, usd: float) -> int:
    """
    Billable SPUs for an OCR job from estimated USD and the OCR page floor.

    ``SPUs = compute_spu_to_charge(usd, min_spu=spu_ocr_min_for_page_count(n_pages))``.
    Returns 0 when ``n_pages <= 0``.
    """

    if n_pages <= 0:
        return 0
    return ad.payments.spu.compute_spu_to_charge(
        usd, min_spu=ad.payments.spu_ocr_min_for_page_count(n_pages)
    )


# --- OCR USD estimates -------------------------------------------------------------------
# Mistral OCR (mistral-ocr-latest, Mistral Vertex): ~$2 per 1000 pages public pricing.
USD_MISTRAL_OCR_PER_PAGE = 0.002

# --- AWS Textract USD estimates (list price, first tier / US public examples) ---------------
# Textract does not return dollars on the API; we approximate for SPU upsizing.
# Tune for your region/tier; see https://aws.amazon.com/textract/pricing/
USD_TEXTRACT_DETECT_PER_PAGE = 0.0015
USD_TEXTRACT_TABLES_PER_PAGE = 0.015
USD_TEXTRACT_FORMS_PER_PAGE = 0.05
USD_TEXTRACT_SIGNATURES_PER_PAGE = 0.0035
# Layout is bundled with Tables when both are on (no extra line in AWS examples).
# Layout without Tables: approximate same Analyze tier as Tables-only (first tier).
USD_TEXTRACT_LAYOUT_STANDALONE_PER_PAGE = 0.015


def textract_usd_cost(n_pages: int, feature_types: list[str]) -> float:
    """
    Rough **list-price** USD for a Textract job (Detect vs Analyze + feature mix).

    Multiplies **per-page** rates by ``n_pages``. Uses an additive model for Forms /
    Tables / Signatures; Layout is omitted when Tables is also selected (bundling per AWS
    pricing examples). Not an invoice — AWS billing may use volume tiers and bundle rules.
    """
    if n_pages <= 0:
        return 0.0
    fts = set(feature_types)
    if not fts:
        return float(n_pages) * USD_TEXTRACT_DETECT_PER_PAGE

    per_page = 0.0
    if "FORMS" in fts:
        per_page += USD_TEXTRACT_FORMS_PER_PAGE
    if "TABLES" in fts:
        per_page += USD_TEXTRACT_TABLES_PER_PAGE
    if "SIGNATURES" in fts:
        per_page += USD_TEXTRACT_SIGNATURES_PER_PAGE
    if "LAYOUT" in fts and "TABLES" not in fts:
        per_page += USD_TEXTRACT_LAYOUT_STANDALONE_PER_PAGE

    if per_page <= 0.0:
        per_page = USD_TEXTRACT_DETECT_PER_PAGE
    return float(n_pages) * per_page


def mistral_ocr_usd_cost(n_pages: int) -> float:
    """Estimated USD for Mistral OCR (native, Vertex) and LLM-based OCR."""
    if n_pages <= 0:
        return 0.0
    return float(n_pages) * USD_MISTRAL_OCR_PER_PAGE


def textract_spu_and_usd_charge(
    n_pages: int, feature_types: list[str]
) -> tuple[int, float]:
    """
    Billable SPUs for Textract and the USD estimate.

    SPUs = ceil(2 × estimated_usd / price_per_spu), minimum ceil(n_pages / 25).
    When price_per_credit is not configured, falls back to the page-based minimum.
    """
    usd = textract_usd_cost(n_pages, feature_types)
    if n_pages <= 0:
        return (0, usd)

    return (ocr_spu_charge(n_pages, usd), usd)


class TeamOcrTextractSettings(BaseModel):
    """AWS Textract: AnalyzeDocument feature types."""

    model_config = ConfigDict(extra="ignore")

    feature_types: list[str] = Field(default_factory=list)

    @field_validator("feature_types")
    @classmethod
    def _validate_features(cls, v: list[str]) -> list[str]:
        for ft in v:
            if ft not in TEXTRACT_FEATURES:
                raise ValueError(
                    f"Invalid Textract feature {ft!r}; allowed: {sorted(TEXTRACT_FEATURES)}"
                )
        seen: set[str] = set()
        out: list[str] = []
        for ft in v:
            if ft not in seen:
                seen.add(ft)
                out.append(ft)
        return out


class TeamOcrMistralSettings(BaseModel):
    """Optional native Mistral OCR flags (model is fixed in code: mistral-ocr-latest)."""

    model_config = ConfigDict(extra="ignore")


class TeamOcrMistralVertexSettings(BaseModel):
    """Mistral OCR via Vertex AI (region hardcoded to us-central1, model mistral-ocr-2505).
    Credentials come from the GCP cloud_config service account JSON."""

    model_config = ConfigDict(extra="ignore")


class TeamOcrPymupdfSettings(BaseModel):
    """Optional PyMuPDF OCR flags (extraction is local embedded text only)."""

    model_config = ConfigDict(extra="ignore")


class TeamOcrLlmSettings(BaseModel):
    """LLM OCR provider + model when ``mode == \"llm\"``."""

    model_config = ConfigDict(extra="ignore")

    provider: str | None = None
    model: str | None = None


class TeamOcrConfig(BaseModel):
    """Per-team OCR settings."""

    model_config = ConfigDict(extra="ignore")

    mode: OcrMode = "textract"
    textract: TeamOcrTextractSettings = Field(default_factory=TeamOcrTextractSettings)
    mistral: TeamOcrMistralSettings = Field(default_factory=TeamOcrMistralSettings)
    mistral_vertex: TeamOcrMistralVertexSettings = Field(default_factory=TeamOcrMistralVertexSettings)
    pymupdf: TeamOcrPymupdfSettings = Field(default_factory=TeamOcrPymupdfSettings)
    llm: TeamOcrLlmSettings = Field(default_factory=TeamOcrLlmSettings)

    @model_validator(mode="after")
    def _llm_required_when_mode_llm(self) -> TeamOcrConfig:
        if self.mode == "llm":
            if not (self.llm.provider and str(self.llm.provider).strip()):
                raise ValueError('ocr_config: when mode is "llm", llm.provider is required')
            if not (self.llm.model and str(self.llm.model).strip()):
                raise ValueError('ocr_config: when mode is "llm", llm.model is required')
        return self


def max_reserved_spu_for_ocr_config(
    cfg: TeamOcrConfig,
    *,
    pdf_bytes: bytes | None = None,
) -> int:
    """
    Upper-bound SPUs to reserve before an OCR job (credit pre-check).

    Uses PDF page count when ``pdf_bytes`` is provided; otherwise a conservative default.

    ``pymupdf`` mode bills **0** SPU — no reservation.

    For ``textract``, reservation matches :func:`textract_spu_and_usd_charge`
    (heuristic plus optional upsize from estimated AWS USD vs ``price_per_credit``).
    """
    if cfg.mode == "pymupdf":
        return 0
    if pdf_bytes:
        n = ad.common.pdf_page_count(pdf_bytes)
        if n is not None and n > 0:
            if cfg.mode == "textract":
                spus, _ = textract_spu_and_usd_charge(
                    n, list(cfg.textract.feature_types)
                )
                return max(1, spus)
            return max(1, spu_ocr_for_page_count(n))
    if cfg.mode == "textract":
        spus, _ = textract_spu_and_usd_charge(
            100, list(cfg.textract.feature_types)
        )
        return max(1, spus)
    # Unknown page count: reserve as if 100 pages (4 SPUs) to avoid blocking large jobs.
    return max(1, spu_ocr_for_page_count(100))


def _normalize_legacy_ocr_dict(raw: dict[str, Any]) -> dict[str, Any]:
    """Drop deprecated keys from stored team documents."""
    out = dict(raw)
    out.pop("primary_provider", None)
    out.pop("gemini", None)
    out.pop("vertex_ai", None)
    tx = out.get("textract")
    if isinstance(tx, dict) and "enabled" in tx:
        tx = dict(tx)
        tx.pop("enabled", None)
        out["textract"] = tx
    if "mode" not in out:
        out["mode"] = "textract"
    if "mistral" not in out or not isinstance(out.get("mistral"), dict):
        out["mistral"] = {}
    if "mistral_vertex" not in out or not isinstance(out.get("mistral_vertex"), dict):
        out["mistral_vertex"] = {}
    if "llm" not in out or not isinstance(out.get("llm"), dict):
        out["llm"] = {"provider": None, "model": None}
    if "pymupdf" not in out or not isinstance(out.get("pymupdf"), dict):
        out["pymupdf"] = {}
    return out


def _deep_merge_defaults(defaults: dict[str, Any], overrides: dict[str, Any]) -> dict[str, Any]:
    out = dict(defaults)
    for k, v in overrides.items():
        if (
            k in out
            and isinstance(out[k], dict)
            and isinstance(v, dict)
            and not isinstance(v, list)
        ):
            out[k] = _deep_merge_defaults(out[k], v)
        else:
            out[k] = v
    return out


def merge_team_ocr_config(raw: dict[str, Any] | None) -> TeamOcrConfig:
    """Merge stored partial Mongo document with defaults."""
    base = TeamOcrConfig().model_dump()
    if not raw:
        return TeamOcrConfig.model_validate(base)
    raw = _normalize_legacy_ocr_dict(raw)
    merged = _deep_merge_defaults(base, raw)
    try:
        return TeamOcrConfig.model_validate(merged)
    except Exception as e:
        logger.warning(f"Invalid ocr_config document, using defaults: {e}")
        return TeamOcrConfig()


def textract_available() -> bool:
    """Textract reads PDFs from S3: the install's bucket (AWS_S3_BUCKET_NAME), where the S3 blob
    store keeps them or a local-disk install copies them. Without one it is not offered."""
    return bool((os.getenv("AWS_S3_BUCKET_NAME") or "").strip())


async def apply_ocr_config_update(
    stored: dict[str, Any] | None, incoming: dict[str, Any]
) -> dict[str, Any]:
    """
    Merge a partial OCR config update into stored settings, validate, and return a full
    document suitable for persisting on the team.

    Mistral mode requires the Mistral LLM provider to be enabled with an API key in
    ``llm_providers`` (not a standalone env var).
    Mistral Vertex mode requires GCP credentials in cloud_config.
    """
    base = TeamOcrConfig().model_dump()
    merged_in = _normalize_legacy_ocr_dict(dict(incoming))
    merged_stored = _deep_merge_defaults(_normalize_legacy_ocr_dict(stored or {}), merged_in)
    full = _deep_merge_defaults(base, merged_stored)
    cfg = TeamOcrConfig.model_validate(full)
    if cfg.mode == "textract" and not textract_available():
        raise ValueError("AWS Textract is not available: it needs an S3 bucket (AWS_S3_BUCKET_NAME)")
    if cfg.mode == "mistral" and not await ad.ocr.mistral_ocr_provider.mistral_ocr_enabled_from_llm_providers():
        raise ValueError(
            "Mistral OCR is not available: enable the Mistral LLM provider and at least one model "
            "in account LLM settings"
        )
    if cfg.mode == "mistral_vertex":
        db = ad.common.get_async_db()
        if not await ad.cloud.gcp_credentials_configured(db):
            raise ValueError(
                "Mistral Vertex OCR is not available: configure GCP credentials in account settings"
            )
    return cfg.model_dump()


async def ocr_settings_catalog() -> dict[str, Any]:
    """OCR UI / API discovery."""
    db = ad.common.get_async_db()
    return {
        "textract_feature_types": sorted(TEXTRACT_FEATURES),
        "modes": ["textract", "mistral", "mistral_vertex", "llm", "pymupdf"],
        "textract_enabled": textract_available(),
        "mistral_enabled": await ad.ocr.mistral_ocr_provider.mistral_ocr_enabled_from_llm_providers(),
        "mistral_vertex_enabled": await ad.cloud.gcp_credentials_configured(db),
    }


async def fetch_team_ocr_config(analytiq_client, team_id: str) -> TeamOcrConfig:
    """Load team OCR config from MongoDB and merge with defaults."""
    db = ad.common.get_async_db(analytiq_client)
    try:
        oid = ObjectId(team_id)
    except Exception:
        logger.warning(f"Invalid team_id for OCR config: {team_id}")
        return TeamOcrConfig()
    team = await db.teams.find_one({"_id": oid})
    raw = (team or {}).get("ocr_config")
    cfg = merge_team_ocr_config(raw if isinstance(raw, dict) else None)
    # A team that never chose an engine gets Textract's default only where Textract can run;
    # elsewhere (a local disk with no bucket) the PDF's own text.
    if not (isinstance(raw, dict) and raw.get("mode")) and cfg.mode == "textract" and not textract_available():
        cfg = cfg.model_copy(update={"mode": "pymupdf"})
    return cfg


def current_ocr_config_fingerprint(cfg: TeamOcrConfig) -> str:
    """Stable short hash of merged team OCR settings (for bulk ``outdated`` detection)."""
    canonical = json.dumps(cfg.model_dump(mode="json"), sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()[:16]


def is_ocr_config_outdated(stored_metadata: dict[str, Any] | None, cfg: TeamOcrConfig) -> bool:
    """True when stored OCR was produced under different team OCR settings."""
    if not stored_metadata:
        return True
    stored_fp = stored_metadata.get("ocr_config_fingerprint")
    if not isinstance(stored_fp, str) or not stored_fp.strip():
        return True
    return stored_fp.strip() != current_ocr_config_fingerprint(cfg)


def ocr_blob_metadata(cfg: TeamOcrConfig, **extra: Any) -> dict[str, Any]:
    """GridFS metadata for OCR JSON/text blobs including config fingerprint."""
    meta: dict[str, Any] = {
        "ocr_type": cfg.mode,
        "ocr_config_fingerprint": current_ocr_config_fingerprint(cfg),
    }
    meta.update(extra)
    return meta
