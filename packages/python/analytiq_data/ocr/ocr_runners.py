"""
Run OCR for a document PDF blob using team OCR settings.

``TeamOcrConfig.mode`` selects Textract, native Mistral OCR, LLM OCR, or PyMuPDF.
"""
from __future__ import annotations

import asyncio
import logging
from typing import Any

import analytiq_data as ad

from analytiq_data.aws import textract as textract_mod
from analytiq_data.ocr.ocr_config import (
    TeamOcrConfig,
    max_reserved_spu_for_ocr_config,
    mistral_ocr_usd_cost,
    ocr_spu_charge,
    textract_spu_and_usd_charge,
)

logger = logging.getLogger(__name__)


def _textract_page_count(tr: dict[str, Any]) -> int:
    dm = tr.get("DocumentMetadata") or {}
    p = dm.get("Pages")
    if isinstance(p, int) and p > 0:
        return p
    blocks = tr.get("Blocks") or []
    page_blocks = [
        b for b in blocks if isinstance(b, dict) and b.get("BlockType") == "PAGE"
    ]
    if page_blocks:
        return len(page_blocks)
    return 1


def _mistral_page_count(payload: dict[str, Any]) -> int:
    pages = payload.get("pages")
    if isinstance(pages, list) and pages:
        return len(pages)
    return 1


def _llm_page_count(payload: dict[str, Any], pdf_bytes: bytes) -> int:
    pages = payload.get("pages")
    if isinstance(pages, list) and pages:
        return len(pages)
    from analytiq_data.common.pdf_pages import pdf_page_count

    n = pdf_page_count(pdf_bytes)
    return n if n is not None and n > 0 else 1


async def run_document_ocr(
    analytiq_client,
    pdf_bytes: bytes,
    *,
    team_id: str,
    document_id: str,
    cfg: TeamOcrConfig,
    textract_priority: textract_mod.TextractPriority = "high",
    pdf_location: tuple[str, str] | None = None,
) -> dict[str, Any]:
    """
    Run OCR and return a payload suitable for :func:`analytiq_data.ocr.ocr.save_ocr_json`.

    For ``textract``, the return value is Textract-shaped dict with ``Blocks``.
    For ``mistral``, the return value is Mistral ``OCRResponse`` JSON.
    For ``llm``, the return value is ``{ provider, model, pages: [{ index, markdown }] }`` JSON.
    For ``pymupdf``, the return value is ``{ ocr_engine: \"pymupdf\", pages: [...] }`` (0 SPU).

    ``pdf_location`` is ``(bucket, key)`` of the same PDF in the S3 blob store
    (``ad.blobstore.native_location``): Textract reads it there instead of a scratch copy.
    """
    reserved = await asyncio.to_thread(
        max_reserved_spu_for_ocr_config, cfg, pdf_bytes=pdf_bytes
    )
    if reserved > 0:
        await ad.payments.check_spu_limits(team_id, reserved)

    if cfg.mode == "textract":
        try:
            tr = await textract_mod.run_textract(
                analytiq_client,
                pdf_bytes,
                feature_types=list(cfg.textract.feature_types),
                document_id=document_id,
                team_id=team_id,
                priority=textract_priority,
                s3_location=pdf_location,
            )
        except Exception as e:
            logger.error(
                f"OCR engine textract failed for team_id={team_id} document_id={document_id}: {e}"
            )
            raise
        if not isinstance(tr, dict) or not tr:
            raise RuntimeError(
                "Textract did not produce usable output. Check logs and AWS configuration."
            )
        n_pages = _textract_page_count(tr)
        spus, usd = textract_spu_and_usd_charge(
            n_pages, list(cfg.textract.feature_types)
        )
        if spus > 0:
            await ad.payments.record_spu_usage(
                team_id=team_id,
                spus=spus,
                llm_provider="ocr",
                llm_model="ocr",
                operation="ocr",
                actual_cost=usd,
            )
        logger.info(
            f"OCR textract finished team_id={team_id} document_id={document_id} "
            f"pages={n_pages} features={len(cfg.textract.feature_types)} "
            f"usd={usd:.6f} spus={spus}"
        )
        return tr

    if cfg.mode == "mistral":
        from analytiq_data.ocr.mistral_ocr_provider import get_mistral_api_key_for_ocr
        from analytiq_data.ocr.mistral_ocr import mistral_ocr_pdf

        try:
            api_key = await get_mistral_api_key_for_ocr()
            payload = await mistral_ocr_pdf(pdf_bytes, api_key=api_key)
        except Exception as e:
            logger.error(
                f"OCR engine mistral failed for team_id={team_id} document_id={document_id}: {e}"
            )
            raise
        n_pages = _mistral_page_count(payload)
        usd = mistral_ocr_usd_cost(n_pages)
        spus = ocr_spu_charge(n_pages, usd)
        if spus > 0:
            await ad.payments.record_spu_usage(
                team_id=team_id,
                spus=spus,
                llm_provider="ocr",
                llm_model="mistral-ocr",
                operation="ocr",
                actual_cost=usd,
            )
        logger.info(
            f"OCR mistral finished team_id={team_id} document_id={document_id} pages={n_pages} usd={usd:.6f} spus={spus}"
        )
        return payload

    if cfg.mode == "mistral_vertex":
        from analytiq_data.ocr.mistral_vertex_ocr import mistral_vertex_ocr_pdf
        from analytiq_data.cloud.cloud_config import get_gcp_service_account_json

        try:
            service_account_json = await get_gcp_service_account_json(analytiq_client)
            payload = await mistral_vertex_ocr_pdf(pdf_bytes, service_account_json=service_account_json)
        except Exception as e:
            logger.error(
                f"OCR engine mistral_vertex failed for team_id={team_id} document_id={document_id}: {e}"
            )
            raise
        n_pages = _mistral_page_count(payload)
        usd = mistral_ocr_usd_cost(n_pages)
        spus = ocr_spu_charge(n_pages, usd)
        if spus > 0:
            await ad.payments.record_spu_usage(
                team_id=team_id,
                spus=spus,
                llm_provider="ocr",
                llm_model="mistral-vertex-ocr",
                operation="ocr",
                actual_cost=usd,
            )
        logger.info(
            f"OCR mistral_vertex finished team_id={team_id} document_id={document_id} pages={n_pages} usd={usd:.6f} spus={spus}"
        )
        return payload

    if cfg.mode == "llm":
        from analytiq_data.ocr.llm_ocr import run_llm_ocr_pdf

        try:
            payload = await run_llm_ocr_pdf(
                analytiq_client,
                pdf_bytes,
                provider_name=cfg.llm.provider or "",
                model=cfg.llm.model or "",
            )
        except Exception as e:
            logger.error(
                f"OCR engine llm failed for team_id={team_id} document_id={document_id}: {e}"
            )
            raise
        n_pages = _llm_page_count(payload, pdf_bytes)
        usd = mistral_ocr_usd_cost(n_pages)
        spus = ocr_spu_charge(n_pages, usd)
        if spus > 0:
            await ad.payments.record_spu_usage(
                team_id=team_id,
                spus=spus,
                llm_provider="ocr",
                llm_model=cfg.llm.model or "llm-ocr",
                operation="ocr",
                actual_cost=usd,
            )
        logger.info(
            f"OCR llm finished team_id={team_id} document_id={document_id} pages={n_pages} usd={usd:.6f} spus={spus}"
        )
        return payload

    if cfg.mode == "pymupdf":
        from analytiq_data.ocr.pymupdf_ocr import extract_pymupdf_pdf

        try:
            payload = await asyncio.to_thread(extract_pymupdf_pdf, pdf_bytes)
        except Exception as e:
            logger.error(
                f"OCR engine pymupdf failed for team_id={team_id} document_id={document_id}: {e}"
            )
            raise
        n_pages = _mistral_page_count(payload)
        logger.info(
            f"OCR pymupdf finished team_id={team_id} document_id={document_id} pages={n_pages} spus=0"
        )
        return payload

    raise RuntimeError(f"Unknown OCR mode: {cfg.mode!r}")
