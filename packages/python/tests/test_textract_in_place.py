"""Textract reads a stored PDF where it is (docs/blob_storage_backend_plan.md, phase 3).

A document's PDF in the S3 blob store is read in place: no scratch copy is uploaded to
``textract/tmp/`` or deleted. A PDF on a local disk, or not yet moved out of GridFS, is handed
over as bytes and Textract reads a scratch copy, as before.
"""

from __future__ import annotations

import asyncio
import base64
from unittest.mock import AsyncMock, MagicMock

import pytest
from bson import ObjectId

import analytiq_data as ad
from analytiq_data.aws import textract as textract_mod
from analytiq_data.aws.aws_client import AsyncAWSClient
from analytiq_data.msg_handlers import process_ocr_msg

from .conftest_utils import TEST_TEAM_ID, client, get_auth_headers

PDF = b"%PDF-1.4\n1 0 obj\n<<>>\nendobj\ntrailer\n<<>>\n%%EOF\n"
RESULT = {"JobStatus": "SUCCEEDED", "Blocks": [], "DocumentMetadata": {"Pages": 1}, "DetectDocumentTextModelVersion": "v1"}


class _Ctx:
    def __init__(self, inner):
        self._inner = inner

    async def __aenter__(self):
        return self._inner

    async def __aexit__(self, *exc):
        return False


@pytest.fixture
def fake_aws(monkeypatch):
    """A fake AWS client: records which service clients were opened and what they were asked."""

    async def _no_sleep(_t):
        return None

    monkeypatch.setattr(asyncio, "sleep", _no_sleep)
    aws = MagicMock()
    aws.s3_bucket_name = "scratch-bucket"
    aws.refresh_credentials = AsyncMock()
    aws.is_refreshable_auth_error = AsyncAWSClient.is_refreshable_auth_error
    s3 = MagicMock()
    s3.put_object = AsyncMock(return_value=None)
    s3.delete_object = AsyncMock(return_value=None)
    textract = MagicMock()
    textract.start_document_text_detection = AsyncMock(return_value={"JobId": "job-1"})
    textract.get_document_text_detection = AsyncMock(side_effect=[RESULT, RESULT])
    opened: list[str] = []

    def _client(name):
        opened.append(name)
        return _Ctx(s3 if name == "s3" else textract)

    aws.client.side_effect = _client
    monkeypatch.setattr(ad.aws, "get_aws_client_for", AsyncMock(return_value=aws))
    return aws, s3, textract, opened


def _location(textract) -> dict:
    return textract.start_document_text_detection.await_args.kwargs["DocumentLocation"]["S3Object"]


@pytest.mark.asyncio
async def test_a_stored_pdf_is_read_in_place(fake_aws):
    _aws, s3, textract, opened = fake_aws
    key = f"prod/teams/{TEST_TEAM_ID}/docs/d1/d1.pdf"
    out = await textract_mod.run_textract(MagicMock(name="c"), PDF, s3_location=("docs-bucket", key))
    assert out["DocumentMetadata"]["Pages"] == 1
    assert _location(textract) == {"Bucket": "docs-bucket", "Name": key}
    assert opened == ["textract"]  # no S3 client: nothing uploaded, nothing deleted
    s3.put_object.assert_not_awaited()
    s3.delete_object.assert_not_awaited()


@pytest.mark.asyncio
async def test_without_a_location_a_scratch_copy_is_used_and_deleted(fake_aws):
    _aws, s3, textract, opened = fake_aws
    await textract_mod.run_textract(MagicMock(name="c"), PDF)
    put = s3.put_object.await_args.kwargs
    assert put["Bucket"] == "scratch-bucket" and put["Key"].startswith("textract/tmp/") and put["Body"] == PDF
    assert _location(textract) == {"Bucket": "scratch-bucket", "Name": put["Key"]}
    s3.delete_object.assert_awaited_once_with(Bucket="scratch-bucket", Key=put["Key"])
    assert opened == ["s3", "textract"]


@pytest.mark.asyncio
async def test_without_a_location_or_a_bucket_textract_says_why(fake_aws):
    aws, _s3, _textract, _opened = fake_aws
    aws.s3_bucket_name = None
    with pytest.raises(RuntimeError, match="Textract needs an S3 bucket"):
        await textract_mod.run_textract(MagicMock(name="c"), PDF)


@pytest.mark.asyncio
async def test_native_location_of_stored_and_older_files(test_db, monkeypatch, tmp_path):
    aq = ad.common.get_analytiq_client()
    doc_id = str(ObjectId())
    row = await ad.blobstore.write_blob(aq, "files", f"{doc_id}.pdf", PDF, {"type": "application/pdf"},
                                        team_id=TEST_TEAM_ID, doc_id=doc_id)
    store = ad.blobstore.get_store(aq)
    assert await ad.blobstore.native_location(aq, "files", f"{doc_id}.pdf") == (store.bucket, row["_id"])

    # Not yet moved out of GridFS, or not there: the bytes are handed over instead.
    await ad.mongodb.save_blob_async(aq, bucket="files", key="old.pdf", blob=PDF, metadata={})
    assert await ad.blobstore.native_location(aq, "files", "old.pdf") is None
    assert await ad.blobstore.native_location(aq, "files", "missing.pdf") is None

    # A local disk: no location AWS can read.
    monkeypatch.setenv("BLOB_BACKEND", "local")
    monkeypatch.setenv("LOCAL_BLOB_ROOT", str(tmp_path))
    other = str(ObjectId())
    await ad.blobstore.write_blob(aq, "files", f"{other}.pdf", PDF, team_id=TEST_TEAM_ID, doc_id=other)
    assert await ad.blobstore.native_location(aq, "files", f"{other}.pdf") is None


@pytest.mark.asyncio
async def test_the_ocr_job_hands_textract_the_stored_pdf(test_db, mock_auth, monkeypatch):
    calls: list[dict] = []

    async def fake_run_textract(_client, blob, **kwargs):
        calls.append({"blob": blob, **kwargs})
        return {"Blocks": [], "DocumentMetadata": {"Pages": 1}}

    monkeypatch.setattr(textract_mod, "run_textract", fake_run_textract)
    r = client.post(
        f"/v0/teams/{TEST_TEAM_ID}/documents",
        json={"documents": [{"name": "a.pdf", "content": f"data:application/pdf;base64,{base64.b64encode(PDF).decode()}"}]},
        headers=get_auth_headers(),
    )
    assert r.status_code == 200, r.text
    doc_id = r.json()["documents"][0]["document_id"]
    # An upload queues OCR only when a tagged prompt needs it: queue it as the OCR button does.
    await ad.queue.send_msg(ad.common.get_analytiq_client(), "ocr", msg={"document_id": doc_id})
    msg = await test_db["queues.ocr"].find_one({"msg.document_id": doc_id})
    assert msg is not None
    await process_ocr_msg(ad.common.get_analytiq_client(), msg, force=True)  # no prompt needs it: forced

    store = ad.blobstore.get_store(ad.common.get_analytiq_client())
    assert len(calls) == 1
    assert calls[0]["s3_location"] == (store.bucket, store.doc_key(TEST_TEAM_ID, doc_id, f"{doc_id}.pdf"))
    assert calls[0]["blob"] == PDF


@pytest.mark.asyncio
async def test_without_a_bucket_textract_is_not_offered(test_db, monkeypatch, tmp_path):
    from analytiq_data.ocr import ocr_config

    assert ocr_config.textract_available() is True  # the tests' moto bucket
    assert (await ocr_config.ocr_settings_catalog())["textract_enabled"] is True

    # A local-disk install with no bucket.
    monkeypatch.setenv("BLOB_BACKEND", "local")
    monkeypatch.setenv("LOCAL_BLOB_ROOT", str(tmp_path))
    monkeypatch.delenv("AWS_S3_BUCKET_NAME")
    assert (await ocr_config.ocr_settings_catalog())["textract_enabled"] is False
    aq = ad.common.get_analytiq_client()
    # A team that never chose an engine gets the PDF's own text; one that chose keeps its choice
    # (a run then fails saying why, rather than silently changing engine).
    assert (await ocr_config.fetch_team_ocr_config(aq, TEST_TEAM_ID)).mode == "pymupdf"
    await test_db.teams.update_one({"_id": ObjectId(TEST_TEAM_ID)}, {"$set": {"ocr_config": {"mode": "textract"}}})
    assert (await ocr_config.fetch_team_ocr_config(aq, TEST_TEAM_ID)).mode == "textract"
    with pytest.raises(ValueError, match="Textract is not available"):
        await ocr_config.apply_ocr_config_update(None, {"mode": "textract"})
