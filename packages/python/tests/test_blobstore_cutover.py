"""The app on the blob store (docs/blob_storage_backend_plan.md).

Every test's app writes to an S3 store on the moto server (``isolated_blob_store_env``). The app
does not read GridFS: files written there by earlier releases are moved by ``blobstore migrate``.
"""

from __future__ import annotations

import base64
from datetime import UTC, datetime

import pytest
from bson import ObjectId

import analytiq_data as ad
from analytiq_data.blobstore import BlobStoreError

from .conftest_utils import TEST_TEAM_ID, client, get_auth_headers

PDF = b"%PDF-1.4\n1 0 obj\n<<>>\nendobj\ntrailer\n<<>>\n%%EOF\n"


def _upload(name: str = "Invoice.pdf", content: bytes = PDF) -> str:
    r = client.post(
        f"/v0/teams/{TEST_TEAM_ID}/documents",
        json={"documents": [{"name": name, "content": f"data:application/pdf;base64,{base64.b64encode(content).decode()}"}]},
        headers=get_auth_headers(),
    )
    assert r.status_code == 200, r.text
    return r.json()["documents"][0]["document_id"]


@pytest.mark.asyncio
async def test_an_upload_lands_in_the_store_with_its_row(test_db, mock_auth):
    doc_id = _upload()
    row = await test_db.blobs.find_one({"bucket": "files", "key": f"{doc_id}.pdf"})
    assert row["state"] == "stored" and row["team_id"] == TEST_TEAM_ID
    assert row["_id"].endswith(f"/teams/{TEST_TEAM_ID}/docs/{doc_id}/{doc_id}.pdf")
    assert row["metadata"]["type"] == "application/pdf" and row["metadata"]["user_file_name"] == "Invoice.pdf"
    assert row["size"] == len(PDF) and row["content_type"] == "application/pdf"
    assert await test_db["files.files"].count_documents({}) == 0  # nothing in GridFS

    store = ad.blobstore.get_store(ad.common.get_analytiq_client())
    assert await store.get(row["_id"]) == PDF

    r = client.get(f"/v0/teams/{TEST_TEAM_ID}/documents/{doc_id}/file", headers=get_auth_headers())
    assert r.status_code == 200 and r.content == PDF


@pytest.mark.asyncio
async def test_deleting_a_document_deletes_its_files_and_rows(test_db, mock_auth):
    doc_id = _upload()
    row = await test_db.blobs.find_one({"bucket": "files", "key": f"{doc_id}.pdf"})
    r = client.delete(f"/v0/teams/{TEST_TEAM_ID}/documents/{doc_id}", headers=get_auth_headers())
    assert r.status_code == 200, r.text
    assert await test_db.blobs.count_documents({}) == 0
    store = ad.blobstore.get_store(ad.common.get_analytiq_client())
    assert await store.stat(row["_id"]) is None


@pytest.mark.asyncio
async def test_a_file_left_in_gridfs_is_not_read_until_it_is_moved(test_db, mock_auth):
    """The app does not read GridFS: a file there is found once `blobstore migrate` moves it."""
    aq = ad.common.get_analytiq_client()
    doc_id = str(ObjectId())
    await ad.mongodb.save_blob_async(aq, bucket="files", key=f"{doc_id}.pdf", blob=PDF, metadata={"type": "application/pdf"})
    await test_db.docs.insert_one({
        "_id": ObjectId(doc_id), "team_id": TEST_TEAM_ID, "user_file_name": "old.pdf",
        "mongo_file_name": f"{doc_id}.pdf", "pdf_file_name": f"{doc_id}.pdf", "upload_date": datetime.now(UTC),
        "tag_ids": [], "state": "uploaded",
    })
    assert await ad.common.get_file_async(aq, f"{doc_id}.pdf") is None

    from analytiq_data.blobstore import migrate as mig

    await mig.migrate_from_gridfs(test_db, ad.blobstore.get_store(aq), buckets=("files",))
    got = await ad.common.get_file_async(aq, f"{doc_id}.pdf")
    assert got["blob"] == PDF and got["metadata"]["type"] == "application/pdf"
    r = client.get(f"/v0/teams/{TEST_TEAM_ID}/documents/{doc_id}/file", headers=get_auth_headers())
    assert r.status_code == 200 and r.content == PDF


@pytest.mark.asyncio
async def test_a_file_in_both_is_read_from_the_store(test_db):
    aq = ad.common.get_analytiq_client()
    doc_id = str(ObjectId())
    await ad.mongodb.save_blob_async(aq, bucket="ocr", key=f"{doc_id}_text", blob=b"old", metadata={"n_pages": 1})
    await ad.ocr.save_ocr_text(aq, doc_id, "new", metadata={"n_pages": 2}, team_id=TEST_TEAM_ID)
    assert await ad.ocr.get_ocr_text(aq, doc_id) == "new"
    assert await ad.ocr.get_ocr_n_pages(aq, doc_id) == 2


@pytest.mark.asyncio
async def test_ocr_results_go_through_the_store(test_db):
    aq = ad.common.get_analytiq_client()
    doc_id = str(ObjectId())
    payload = {"pages": [{"index": 0, "markdown": "# One"}]}
    await ad.ocr.save_ocr_json(aq, doc_id, payload, metadata={"ocr_type": "mistral"}, team_id=TEST_TEAM_ID)
    await ad.ocr.save_ocr_text(aq, doc_id, "page one", page_idx=0, metadata={"n_pages": 1}, team_id=TEST_TEAM_ID)
    await ad.ocr.save_ocr_text(aq, doc_id, "page one", metadata={"n_pages": 1, "ocr_type": "mistral"}, team_id=TEST_TEAM_ID)

    assert await ad.ocr.get_ocr_json(aq, doc_id) == payload
    assert await ad.ocr.get_ocr_text(aq, doc_id, 0) == "page one"
    assert (await ad.ocr.get_ocr_metadata(aq, doc_id))["ocr_type"] == "mistral"
    keys = sorted([r["_id"].rsplit("/", 1)[1] async for r in test_db.blobs.find({"bucket": "ocr"})])
    assert keys == ["json", "text", "text_page_0"]
    assert await test_db["ocr.files"].count_documents({}) == 0

    await ad.ocr.delete_ocr_all(aq, doc_id)
    assert await test_db.blobs.count_documents({}) == 0


@pytest.mark.asyncio
async def test_resolve_owner_finds_the_team_of_each_kind_of_file(test_db):
    doc_id, exec_id, flow_id, rev_id = ObjectId(), ObjectId(), ObjectId(), ObjectId()
    await test_db.docs.insert_one({"_id": doc_id, "team_id": TEST_TEAM_ID, "mongo_file_name": f"{doc_id}.docx",
                                   "pdf_file_name": "6579a94b1f1d8f5a8e9c0999.pdf"})
    await test_db.flow_executions.insert_one({"_id": exec_id, "team_id": "t2"})
    await test_db.flows.insert_one({"_id": flow_id, "team_id": "t3"})
    await test_db.flow_revisions.insert_one({"_id": rev_id, "flow_id": str(flow_id)})

    owner = ad.blobstore.resolve_owner
    assert await owner(test_db, "files", f"{doc_id}.docx") == (TEST_TEAM_ID, str(doc_id))
    assert await owner(test_db, "files", "6579a94b1f1d8f5a8e9c0999.pdf") == (TEST_TEAM_ID, str(doc_id))
    assert await owner(test_db, "ocr", f"{doc_id}_text_page_2") == (TEST_TEAM_ID, str(doc_id))
    assert await owner(test_db, "flow_blobs", f"{exec_id}/n1/0/data") == ("t2", None)
    assert await owner(test_db, "flow_pins", f"pin/{rev_id}/n1/0/0/data/f.pdf") == ("t3", None)
    assert await owner(test_db, "files", "nobody.pdf") is None
    assert await owner(test_db, "flow_blobs", "not-an-id/x") is None

    with pytest.raises(BlobStoreError, match="pass its team"):
        await ad.blobstore.write_blob(ad.common.get_analytiq_client(), "files", "nobody.pdf", b"x")


@pytest.mark.asyncio
async def test_find_metadata_reads_the_rows_only(test_db):
    aq = ad.common.get_analytiq_client()
    a, b = str(ObjectId()), str(ObjectId())
    await ad.ocr.save_ocr_text(aq, a, "x", metadata={"ocr_type": "textract"}, team_id=TEST_TEAM_ID)
    await ad.mongodb.save_blob_async(aq, bucket="ocr", key=f"{b}_text", blob=b"y", metadata={"ocr_type": "mistral"})
    found = await ad.blobstore.find_metadata(aq, "ocr", [f"{a}_text", f"{b}_text", "missing_text"])
    assert found == {f"{a}_text": {"ocr_type": "textract"}}  # GridFS is not read


@pytest.mark.asyncio
async def test_flow_file_prefix_deletes(test_db):
    aq = ad.common.get_analytiq_client()
    exec_id = str(ObjectId())
    for node in ("n1", "n2"):
        await ad.blobstore.write_blob(aq, "flow_blobs", f"{exec_id}/{node}/0/data", b"new", {"mime_type": "text/plain"}, team_id=TEST_TEAM_ID)
    other = await ad.blobstore.write_blob(aq, "flow_blobs", "6579a94b1f1d8f5a8e9c0777/n/0/d", b"keep", team_id=TEST_TEAM_ID)

    assert await ad.blobstore.remove_blobs_by_prefix(aq, "flow_blobs", f"{exec_id}/") == 2
    assert await ad.blobstore.read_blob(aq, "flow_blobs", f"{exec_id}/n1/0/data") is None
    assert await ad.blobstore.read_blob(aq, "flow_blobs", f"{exec_id}/n2/0/data") is None
    assert await test_db.blobs.count_documents({"_id": other["_id"]}) == 1


def test_the_app_needs_a_store(monkeypatch):
    monkeypatch.delenv("BLOB_BACKEND")
    monkeypatch.delenv("AWS_S3_BUCKET_NAME")
    with pytest.raises(BlobStoreError, match="No blob store"):
        ad.blobstore.require_store()
    with pytest.raises(BlobStoreError, match="No blob store"):
        ad.blobstore.get_store(ad.common.get_analytiq_client())


@pytest.mark.asyncio
async def test_a_local_store_is_checked_at_startup(monkeypatch, tmp_path):
    aq = ad.common.get_analytiq_client()
    monkeypatch.setenv("BLOB_BACKEND", "local")
    monkeypatch.setenv("LOCAL_BLOB_ROOT", str(tmp_path / "blobs"))
    await ad.blobstore.check_store_at_startup(aq)  # a usable root: no error, no file left
    assert not any(p.is_file() for p in (tmp_path / "blobs").rglob("*"))

    (tmp_path / "file").write_text("not a folder")
    monkeypatch.setenv("LOCAL_BLOB_ROOT", str(tmp_path / "file"))
    with pytest.raises(BlobStoreError, match="cannot be used"):
        await ad.blobstore.check_store_at_startup(aq)


@pytest.mark.asyncio
async def test_the_stored_bucket_name_is_removed(test_db, monkeypatch, caplog):
    from analytiq_data.migrations.migration import RemoveStoredS3BucketName

    monkeypatch.setenv("AWS_S3_BUCKET_NAME", "env-bucket")
    await test_db.cloud_config.insert_one({"type": "aws", "s3_bucket_name": "ui-bucket", "region": "eu-west-1"})
    assert await RemoveStoredS3BucketName().up(test_db) is True
    doc = await test_db.cloud_config.find_one({"type": "aws"})
    assert "s3_bucket_name" not in doc and doc["region"] == "eu-west-1"
    assert doc["legacy_s3_bucket_name"] == "ui-bucket"  # kept for the "no blob store" error
    assert "differs from AWS_S3_BUCKET_NAME" in caplog.text
    assert await RemoveStoredS3BucketName().down(test_db) is True
    assert (await test_db.cloud_config.find_one({"type": "aws"}))["s3_bucket_name"] == "env-bucket"



@pytest.mark.asyncio
async def test_no_store_names_the_bucket_this_install_used_before(test_db, monkeypatch):
    """A standalone AWS Marketplace instance had its bucket only in System > AWS: after migration 55
    the startup error names it and the line to add."""
    monkeypatch.delenv("BLOB_BACKEND")
    monkeypatch.delenv("AWS_S3_BUCKET_NAME")
    with pytest.raises(BlobStoreError, match="No blob store") as plain:
        await ad.blobstore.require_store_or_explain(test_db)
    assert "override.env" not in str(plain.value)

    await test_db.cloud_config.insert_one({"type": "aws", "legacy_s3_bucket_name": "old-docs-bucket"})
    with pytest.raises(BlobStoreError, match="AWS_S3_BUCKET_NAME=old-docs-bucket") as named:
        await ad.blobstore.require_store_or_explain(test_db)
    assert "/etc/docrouter/override.env" in str(named.value)

    monkeypatch.setenv("AWS_S3_BUCKET_NAME", "old-docs-bucket")
    assert (await ad.blobstore.require_store_or_explain(test_db)).startswith("s3://old-docs-bucket/")
