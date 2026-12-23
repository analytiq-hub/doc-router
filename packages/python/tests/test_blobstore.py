"""The blob store and its ``blobs`` rows (docs/blob_storage_backend_plan.md, phase 1).

The contract tests run on every backend (``blob_store``: S3 on a moto server, and a local disk);
a backend's own behavior follows, then the ``blobs`` rows and their sweeper. Nothing here reaches
a real bucket: ``isolated_blob_store_env`` clears the developer's settings.
"""

from __future__ import annotations

import asyncio
import os
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest

import analytiq_data as ad
from analytiq_data.blobstore import BlobNotFoundError, BlobStoreError, KeyedStore, env_segment, sha256_hex

TEAM = "6579a94b1f1d8f5a8e9c0123"
DOC = "6579a94b1f1d8f5a8e9c0456"


def _doc_key(store, name: str = "doc.pdf", doc: str = DOC) -> str:
    return store.doc_key(TEAM, doc, name)


async def _read_stream(store, key: str) -> bytes:
    chunks = await store.open_stream(key, chunk_size=4)
    return b"".join([c async for c in chunks])


# -- the contract, on every backend ---------------------------------------------------------


@pytest.mark.asyncio
async def test_a_put_is_read_back_and_replaced_whole(blob_store):
    key = _doc_key(blob_store)
    info = await blob_store.put(key, b"%PDF-1.4 first, and longer", "application/pdf")
    assert info.size == 26 and info.sha256 == sha256_hex(b"%PDF-1.4 first, and longer")
    assert await blob_store.get(key) == b"%PDF-1.4 first, and longer"

    await blob_store.put(key, b"second", "application/pdf")
    assert await blob_store.get(key) == b"second"
    stat = await blob_store.stat(key)
    assert stat.size == 6 and stat.last_modified is not None
    assert await blob_store.sha256(key) == sha256_hex(b"second")


@pytest.mark.asyncio
async def test_a_missing_file(blob_store):
    key = _doc_key(blob_store, "missing.pdf")
    with pytest.raises(BlobNotFoundError):
        await blob_store.get(key)
    with pytest.raises(BlobNotFoundError):
        await blob_store.open_stream(key)
    with pytest.raises(BlobNotFoundError):
        await blob_store.get_range(key, 0, 3)
    with pytest.raises(BlobNotFoundError):
        await blob_store.sha256(key)
    assert await blob_store.stat(key) is None
    await blob_store.delete(key)  # not an error


@pytest.mark.asyncio
async def test_ranges_and_streams(blob_store):
    key = _doc_key(blob_store)
    await blob_store.put(key, b"0123456789abcdef")
    assert await blob_store.get_range(key, 2, 5) == b"2345"
    assert await blob_store.get_range(key, 10, 15) == b"abcdef"
    assert await _read_stream(blob_store, key) == b"0123456789abcdef"


@pytest.mark.asyncio
async def test_an_empty_file(blob_store):
    key = _doc_key(blob_store, "empty.txt")
    await blob_store.put(key, b"", "text/plain")
    assert await blob_store.get(key) == b""
    assert (await blob_store.stat(key)).size == 0


@pytest.mark.asyncio
async def test_delete_and_delete_prefix(blob_store):
    other_doc = "6579a94b1f1d8f5a8e9c0789"
    keys = [
        _doc_key(blob_store, "doc.pdf"),
        blob_store.ocr_key(TEAM, DOC, "json"),
        blob_store.ocr_key(TEAM, DOC, "text_page_1"),
        _doc_key(blob_store, "other.pdf", other_doc),
    ]
    for key in keys:
        await blob_store.put(key, b"x")

    await blob_store.delete(keys[0])
    assert await blob_store.stat(keys[0]) is None

    assert await blob_store.delete_prefix(blob_store.doc_prefix(TEAM, DOC)) == 2
    assert await blob_store.stat(keys[1]) is None and await blob_store.stat(keys[2]) is None
    assert await blob_store.get(keys[3]) == b"x"  # another document's files stay
    assert await blob_store.delete_prefix(blob_store.doc_prefix(TEAM, DOC)) == 0


@pytest.mark.asyncio
async def test_iter_keys_lists_everything_under_a_prefix(blob_store):
    keys = {
        _doc_key(blob_store, "doc.pdf"),
        blob_store.ocr_key(TEAM, DOC, "json"),
        blob_store.flow_key(TEAM, "e1/n1/0/data"),
        blob_store.pin_key(TEAM, "pin/r1/n1/0/0/data/f.pdf"),
    }
    for key in keys:
        await blob_store.put(key, b"x")
    assert {k async for k in blob_store.iter_keys(blob_store.prefix)} == keys
    flows = {k async for k in blob_store.iter_keys(blob_store.flow_prefix(TEAM))}
    assert flows == {k for k in keys if "/flows/" in k}
    assert [k async for k in blob_store.iter_keys(blob_store.team_prefix("nobody"))] == []


@pytest.mark.asyncio
async def test_keys_outside_the_environment_are_refused(blob_store):
    for key in ("other-env/teams/t/docs/d/f.pdf", "pytest-blob", "pytest-blob/"):
        with pytest.raises(BlobStoreError):
            await blob_store.put(key, b"x")
        with pytest.raises(BlobStoreError):
            await blob_store.get(key)
    with pytest.raises(BlobStoreError):
        await blob_store.delete_prefix("other-env/")
    with pytest.raises(BlobStoreError):
        await blob_store.delete_prefix(f"{blob_store.prefix}teams")  # a prefix ends with /


@pytest.mark.asyncio
async def test_describe_and_native_location(blob_store):
    key = _doc_key(blob_store)
    if blob_store.backend == "s3":
        assert blob_store.describe() == f"s3://{blob_store.bucket}/pytest-blob/"
        assert blob_store.native_location(key) == (blob_store.bucket, key)
    else:
        assert blob_store.describe().startswith("local:") and blob_store.describe().endswith("/pytest-blob/")
        assert blob_store.native_location(key) is None


@pytest.mark.asyncio
async def test_check_store_writes_reads_and_deletes(blob_store):
    ok, detail = await ad.blobstore.check_store(blob_store)
    assert ok, detail
    assert blob_store.describe() in detail
    assert [k async for k in blob_store.iter_keys(blob_store.prefix)] == []


# -- keys -----------------------------------------------------------------------------------


def test_env_segment():
    assert env_segment("prod") == "prod"
    assert env_segment("pytest_gw0") == "pytest-gw0"
    assert env_segment("Dev") == "dev"
    for bad in ("", "1prod", "prod/x", "a" * 33, "pytest_" + "0" * 36, "../x"):
        with pytest.raises(BlobStoreError):
            env_segment(bad)


def test_store_keys_follow_delta_s_layout_from_the_gridfs_keys():
    s = KeyedStore("prod")
    assert s.store_key(TEAM, "files", f"{DOC}.pdf", doc_id=DOC) == f"prod/teams/{TEAM}/docs/{DOC}/{DOC}.pdf"
    assert s.store_key(TEAM, "ocr", f"{DOC}_json") == f"prod/teams/{TEAM}/docs/{DOC}/ocr/json"
    assert s.store_key(TEAM, "ocr", f"{DOC}_text") == f"prod/teams/{TEAM}/docs/{DOC}/ocr/text"
    assert s.store_key(TEAM, "ocr", f"{DOC}_text_page_12") == f"prod/teams/{TEAM}/docs/{DOC}/ocr/text_page_12"
    assert s.store_key(TEAM, "flow_blobs", "e1/n1/0/data") == f"prod/teams/{TEAM}/flows/e1/n1/0/data"
    assert s.store_key(TEAM, "flow_blobs", "e1/sub/s1/n1/0/data") == f"prod/teams/{TEAM}/flows/e1/sub/s1/n1/0/data"
    assert (
        s.store_key(TEAM, "flow_pins", "pin/r1/n1/0/0/data/f.pdf")
        == f"prod/teams/{TEAM}/flows/pins/r1/n1/0/0/data/f.pdf"
    )
    assert ad.blobstore.ocr_doc_id(f"{DOC}_text_page_3") == DOC


@pytest.mark.parametrize(
    "bucket,key,doc_id",
    [
        ("files", "x.pdf", None),  # a document's file needs its id
        ("files", "../x.pdf", DOC),
        ("ocr", "not-an-ocr-key", None),
        ("flow_blobs", "e1/../../other", None),
        ("flow_blobs", "/abs", None),
        ("flow_pins", "nopin/r1/x", None),
        ("nope", "k", None),
    ],
)
def test_bad_keys_are_refused(bucket, key, doc_id):
    with pytest.raises(BlobStoreError):
        KeyedStore("prod").store_key(TEAM, bucket, key, doc_id=doc_id)


def test_ids_must_be_plain():
    with pytest.raises(BlobStoreError):
        KeyedStore("prod").team_prefix("../t")
    with pytest.raises(BlobStoreError):
        KeyedStore("prod").doc_prefix(TEAM, "a/b")


# -- the local disk -------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_local_files_are_plain_files(tmp_path):
    store = ad.blobstore.make_local_store(str(tmp_path), env_name="prod")
    key = store.doc_key(TEAM, DOC, f"{DOC}.pdf")
    await store.put(key, b"%PDF", "application/pdf")
    path = tmp_path / key
    assert path.read_bytes() == b"%PDF"
    assert [p.name for p in path.parent.iterdir()] == [f"{DOC}.pdf"]  # no temporary or side files


@pytest.mark.asyncio
async def test_local_delete_removes_the_empty_folders_up_to_the_environment(tmp_path):
    store = ad.blobstore.make_local_store(str(tmp_path), env_name="prod")
    key = store.ocr_key(TEAM, DOC, "json")
    await store.put(key, b"{}")
    await store.delete(key)
    assert not (tmp_path / "prod" / "teams").exists()
    assert (tmp_path / "prod").is_dir()


@pytest.mark.asyncio
async def test_local_paths_outside_the_root_are_refused(tmp_path):
    store = ad.blobstore.make_local_store(str(tmp_path / "root"), env_name="prod")
    for key in (
        "prod/teams/t/../../../escape",
        "prod/teams/t/docs/d/a\\b",
        "prod/teams/t/docs/d/c:x",
        "prod/teams/t/docs/d/.tmp-x",
    ):
        with pytest.raises(BlobStoreError):
            await store.put(key, b"x")
    assert not (tmp_path / "escape").exists()


@pytest.mark.asyncio
async def test_check_store_reports_a_store_it_cannot_write(tmp_path):
    root = tmp_path / "ro"
    root.write_text("not a folder")  # the root is a file: nothing can be written under it
    ok, detail = await ad.blobstore.check_store(ad.blobstore.make_local_store(str(root), env_name="prod"))
    assert not ok and "could not write" in detail


# -- S3 -------------------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_s3_objects_carry_their_type_and_no_user_metadata(s3_blob_bucket, moto_s3_endpoint):
    import boto3

    store = ad.blobstore.make_s3_store(None, bucket=s3_blob_bucket, env_name="prod", encryption={})
    key = store.doc_key(TEAM, DOC, f"{DOC}.pdf")
    await store.put(key, b"%PDF", "application/pdf")
    head = boto3.client(
        "s3", endpoint_url=moto_s3_endpoint, region_name="us-east-1",
        aws_access_key_id="testing", aws_secret_access_key="testing",
    ).head_object(Bucket=s3_blob_bucket, Key=key)
    assert head["ContentType"] == "application/pdf"
    assert head.get("Metadata") == {}


@pytest.mark.asyncio
async def test_setup_check_covers_the_s3_blob_store(s3_blob_bucket, monkeypatch):
    from analytiq_data.aws import setup_check

    monkeypatch.setenv("AWS_S3_BUCKET_NAME", s3_blob_bucket)
    monkeypatch.setenv("ENV", "prod")
    result = await setup_check._check_blob_store(None)
    assert result["name"] == "Bucket blob store" and result["service"] == "s3"
    assert result["status"] == "ok", result
    assert f"s3://{s3_blob_bucket}/prod/" in result["detail"]


# -- the blobs rows -------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_save_records_a_row_and_load_returns_what_gridfs_returned(test_db, blob_store):
    row = await ad.blobstore.save_blob(
        test_db, blob_store, team_id=TEAM, bucket="files", key=f"{DOC}.pdf", doc_id=DOC,
        data=b"%PDF-1.4", content_type="application/pdf",
        metadata={"type": "application/pdf", "user_file_name": "é.pdf", "size": 8},
    )
    store_key = blob_store.doc_key(TEAM, DOC, f"{DOC}.pdf")
    assert row["_id"] == store_key and row["state"] == "stored" and "pending" not in row
    assert row["team_id"] == TEAM and row["bucket"] == "files" and row["key"] == f"{DOC}.pdf"
    assert row["size"] == 8 and row["sha256"] == sha256_hex(b"%PDF-1.4")
    assert row["content_type"] == "application/pdf"
    assert await blob_store.get(store_key) == b"%PDF-1.4"

    got = await ad.blobstore.load_blob(test_db, blob_store, "files", f"{DOC}.pdf")
    assert got["blob"] == b"%PDF-1.4"
    assert got["metadata"] == {"type": "application/pdf", "user_file_name": "é.pdf", "size": 8}
    assert got["upload_date"] is not None and got["content_type"] == "application/pdf"
    assert await ad.blobstore.load_blob(test_db, blob_store, "files", "nope.pdf") is None


@pytest.mark.asyncio
async def test_saving_again_replaces_the_file_and_its_row(test_db, blob_store):
    args = dict(team_id=TEAM, bucket="ocr", key=f"{DOC}_text")
    await ad.blobstore.save_blob(test_db, blob_store, data=b"one", metadata={"n_pages": 1}, **args)
    await ad.blobstore.save_blob(test_db, blob_store, data=b"two!", metadata={"n_pages": 2}, **args)
    assert await test_db.blobs.count_documents({}) == 1
    got = await ad.blobstore.load_blob(test_db, blob_store, "ocr", f"{DOC}_text")
    assert got["blob"] == b"two!" and got["metadata"] == {"n_pages": 2} and got["size"] == 4


@pytest.mark.asyncio
async def test_delete_and_delete_prefix_remove_files_and_rows(test_db, blob_store):
    for key in (f"{DOC}_json", f"{DOC}_text", f"{DOC}_text_page_1"):
        await ad.blobstore.save_blob(test_db, blob_store, team_id=TEAM, bucket="ocr", key=key, data=b"x")
    await ad.blobstore.save_blob(test_db, blob_store, team_id=TEAM, bucket="flow_blobs", key="e1/n/0/data", data=b"y")

    assert await ad.blobstore.delete_blob(test_db, blob_store, "ocr", f"{DOC}_json") is True
    assert await ad.blobstore.delete_blob(test_db, blob_store, "ocr", f"{DOC}_json") is False
    assert await blob_store.stat(blob_store.ocr_key(TEAM, DOC, "json")) is None

    assert await ad.blobstore.delete_blob_prefix(test_db, blob_store, blob_store.doc_prefix(TEAM, DOC)) == 2
    assert await test_db.blobs.count_documents({}) == 1  # the flow file stays
    assert [k async for k in blob_store.iter_keys(blob_store.doc_prefix(TEAM, DOC))] == []


@pytest.mark.asyncio
async def test_a_failed_write_leaves_a_pending_row_the_sweep_drops(test_db, blob_store, monkeypatch):
    async def broken_put(*a, **k):
        raise BlobStoreError("the store is down")

    monkeypatch.setattr(blob_store, "put", broken_put)
    with pytest.raises(BlobStoreError):
        await ad.blobstore.save_blob(test_db, blob_store, team_id=TEAM, bucket="ocr", key=f"{DOC}_json", data=b"x")
    row = await test_db.blobs.find_one({})
    assert row["state"] == "pending" and row["pending"]["sha256"] == sha256_hex(b"x")
    assert await ad.blobstore.find_blob(test_db, "ocr", f"{DOC}_json") is None  # not readable yet

    assert await ad.blobstore.sweep(test_db, blob_store) == {"completed": 0, "dropped": 0, "deleted": 0}  # too recent
    counts = await ad.blobstore.sweep(test_db, blob_store, older_than_secs=0)
    assert counts == {"completed": 0, "dropped": 1, "deleted": 0}
    assert await test_db.blobs.count_documents({}) == 0


@pytest.mark.asyncio
async def test_a_failed_replacement_keeps_the_stored_version(test_db, blob_store, monkeypatch):
    args = dict(team_id=TEAM, bucket="ocr", key=f"{DOC}_text")
    await ad.blobstore.save_blob(test_db, blob_store, data=b"old", metadata={"n_pages": 1}, **args)

    async def broken_put(*a, **k):
        raise BlobStoreError("the store is down")

    monkeypatch.setattr(blob_store, "put", broken_put)
    with pytest.raises(BlobStoreError):
        await ad.blobstore.save_blob(test_db, blob_store, data=b"new", metadata={"n_pages": 2}, **args)
    monkeypatch.undo()

    got = await ad.blobstore.load_blob(test_db, blob_store, "ocr", f"{DOC}_text")
    assert got["blob"] == b"old" and got["metadata"] == {"n_pages": 1}
    assert (await ad.blobstore.sweep(test_db, blob_store, older_than_secs=0))["dropped"] == 1
    row = await test_db.blobs.find_one({})
    assert row["state"] == "stored" and "pending" not in row and row["sha256"] == sha256_hex(b"old")


@pytest.mark.asyncio
async def test_a_write_interrupted_after_the_upload_is_completed_by_the_sweep(test_db, blob_store):
    store_key = blob_store.ocr_key(TEAM, DOC, "json")
    await blob_store.put(store_key, b"{}")
    await test_db.blobs.insert_one({
        "_id": store_key, "team_id": TEAM, "bucket": "ocr", "key": f"{DOC}_json", "state": "pending",
        "created_at": datetime.now(UTC),
        "pending": {
            "content_type": "application/json", "size": 2, "sha256": sha256_hex(b"{}"),
            "metadata": {"ocr_type": "textract"}, "id": "x", "at": datetime.now(UTC) - timedelta(hours=1),
        },
    })
    counts = await ad.blobstore.sweep(test_db, blob_store)
    assert counts == {"completed": 1, "dropped": 0, "deleted": 0}
    got = await ad.blobstore.load_blob(test_db, blob_store, "ocr", f"{DOC}_json")
    assert got["blob"] == b"{}" and got["metadata"] == {"ocr_type": "textract"}


@pytest.mark.asyncio
async def test_a_failed_delete_is_retried_by_the_sweep(test_db, blob_store, monkeypatch):
    await ad.blobstore.save_blob(test_db, blob_store, team_id=TEAM, bucket="ocr", key=f"{DOC}_json", data=b"x")

    async def broken_delete(*a, **k):
        raise BlobStoreError("the store is down")

    monkeypatch.setattr(blob_store, "delete", broken_delete)
    with pytest.raises(BlobStoreError):
        await ad.blobstore.delete_blob(test_db, blob_store, "ocr", f"{DOC}_json")
    monkeypatch.undo()
    assert (await test_db.blobs.find_one({}))["state"] == "deleting"
    assert await ad.blobstore.find_blob(test_db, "ocr", f"{DOC}_json") is None

    counts = await ad.blobstore.sweep(test_db, blob_store, older_than_secs=0)
    assert counts == {"completed": 0, "dropped": 0, "deleted": 1}
    assert await test_db.blobs.count_documents({}) == 0
    assert await blob_store.stat(blob_store.ocr_key(TEAM, DOC, "json")) is None


@pytest.mark.asyncio
async def test_the_sweep_leaves_other_environments_rows(test_db, blob_store):
    await test_db.blobs.insert_one({
        "_id": f"other-env/teams/{TEAM}/docs/{DOC}/ocr/json", "state": "deleting",
        "updated_at": datetime.now(UTC) - timedelta(hours=1),
    })
    assert await ad.blobstore.sweep(test_db, blob_store, older_than_secs=0) == {"completed": 0, "dropped": 0, "deleted": 0}
    assert await test_db.blobs.count_documents({}) == 1


# -- the configuration ----------------------------------------------------------------------


def test_the_tests_use_the_moto_bucket(default_blob_bucket, moto_s3_endpoint):
    assert os.environ["AWS_S3_BUCKET_NAME"] == default_blob_bucket
    assert os.environ["S3_ENDPOINT_URL"] == moto_s3_endpoint
    assert os.environ["AWS_ACCESS_KEY_ID"] == "testing"
    assert ad.blobstore.make_blob_store(None).describe().startswith(f"s3://{default_blob_bucket}/")


def test_configured_backend(monkeypatch, tmp_path):
    monkeypatch.delenv("BLOB_BACKEND")
    monkeypatch.delenv("AWS_S3_BUCKET_NAME")
    assert ad.blobstore.make_blob_store(None) is None
    with pytest.raises(BlobStoreError, match="No blob store"):
        ad.blobstore.require_store()
    assert ad.blobstore.configured_backend({}) is None
    assert ad.blobstore.configured_backend({"AWS_S3_BUCKET_NAME": "b"}) == "s3"
    assert ad.blobstore.configured_backend({"BLOB_BACKEND": "local", "AWS_S3_BUCKET_NAME": "b"}) == "local"
    with pytest.raises(BlobStoreError):
        ad.blobstore.configured_backend({"BLOB_BACKEND": "gridfs"})

    monkeypatch.setenv("ENV", "prod")
    monkeypatch.setenv("BLOB_BACKEND", "local")
    with pytest.raises(BlobStoreError, match="LOCAL_BLOB_ROOT"):
        ad.blobstore.make_blob_store(None)
    monkeypatch.setenv("LOCAL_BLOB_ROOT", str(tmp_path))
    store = ad.blobstore.make_blob_store(None)
    assert store.backend == "local" and store.root == Path(tmp_path).resolve()
    assert ad.blobstore.describe_configured_store() == f"local:{Path(tmp_path).resolve().as_posix()}/prod/"

    monkeypatch.setenv("BLOB_BACKEND", "s3")
    monkeypatch.setenv("AWS_S3_BUCKET_NAME", "my-bucket")
    assert ad.blobstore.describe_configured_store() == "s3://my-bucket/prod/"
    monkeypatch.setenv("ENV", "pytest_" + "0" * 36)
    assert ad.blobstore.describe_configured_store().startswith("misconfigured:")


@pytest.mark.asyncio
async def test_s3_operations_share_one_client_per_event_loop(s3_blob_bucket):
    """Opening an S3 client costs tens of milliseconds of CPU and a new connection pool: the store
    reuses one per event loop (tests_scale stalled when every call opened its own)."""
    store = ad.blobstore.make_s3_store(None, bucket=s3_blob_bucket, env_name="prod", encryption={})
    async with store._open() as first:
        pass
    for i in range(5):
        await store.put(store.doc_key(TEAM, DOC, f"f{i}.pdf"), b"x")
    async with store._open() as again:
        assert again is first
    other = ad.blobstore.make_s3_store(None, bucket=s3_blob_bucket, env_name="prod", encryption={})
    async with other._open() as shared:
        assert shared is first  # same endpoint and settings: the same client


@pytest.mark.asyncio
async def test_close_clients_closes_the_loops_s3_client(s3_blob_bucket):
    """A command closes its S3 client before its loop ends (no unclosed-session noise at exit)."""
    from analytiq_data.blobstore import factory

    store = ad.blobstore.make_s3_store(None, bucket=s3_blob_bucket, env_name="prod", encryption={})
    await store.put(store.doc_key(TEAM, DOC, "f.pdf"), b"x")
    loop = asyncio.get_running_loop()
    assert factory._loop_clients.get(loop)
    await ad.blobstore.close_clients()
    assert not factory._loop_clients.get(loop)
    assert await store.get(store.doc_key(TEAM, DOC, "f.pdf")) == b"x"  # a new client opens as needed
