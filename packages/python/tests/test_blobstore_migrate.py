"""``uv run blobstore migrate|status|purge`` (docs/blob_storage_backend_plan.md, phase 4)."""

from __future__ import annotations

from datetime import datetime

import pytest
from bson import ObjectId

import analytiq_data as ad
from analytiq_data.blobstore import BlobStoreError, cli, sha256_hex
from analytiq_data.blobstore import migrate as mig

from .conftest_utils import TEST_TEAM_ID

PDF = b"%PDF-1.4 a stored document"


async def _gridfs_corpus(test_db) -> dict:
    """Files written before the upgrade: in GridFS, each owned by a document, execution or flow,
    plus one orphan."""
    aq = ad.common.get_analytiq_client()
    doc, exec_id, flow, rev = ObjectId(), ObjectId(), ObjectId(), ObjectId()
    await test_db.docs.insert_one({"_id": doc, "team_id": TEST_TEAM_ID, "mongo_file_name": f"{doc}.docx",
                                   "pdf_file_name": f"{doc}.pdf"})
    await test_db.flow_executions.insert_one({"_id": exec_id, "team_id": TEST_TEAM_ID})
    await test_db.flows.insert_one({"_id": flow, "team_id": TEST_TEAM_ID})
    await test_db.flow_revisions.insert_one({"_id": rev, "flow_id": str(flow)})
    files = {
        ("files", f"{doc}.docx"): (b"docx bytes", {"type": "application/msword", "user_file_name": "é.docx"}),
        ("files", f"{doc}.pdf"): (PDF, {"type": "application/pdf"}),
        ("ocr", f"{doc}_json"): (b'{"Blocks": []}', {"ocr_type": "textract"}),
        ("ocr", f"{doc}_text"): (b"page text", {"n_pages": 1, "ocr_type": "textract"}),
        ("flow_blobs", f"{exec_id}/n1/0/data"): (b"flow file", {"mime_type": "text/plain", "file_name": "a.txt"}),
        ("flow_pins", f"pin/{rev}/n1/0/0/data/p.pdf"): (b"pinned", {"mime_type": "application/pdf"}),
        ("files", "orphan.pdf"): (b"nobody's", {"type": "application/pdf"}),
    }
    for (bucket, key), (data, meta) in files.items():
        await ad.mongodb.save_blob_async(aq, bucket=bucket, key=key, blob=data, metadata=meta)
    # An old date, kept by the move (the OCR date shown comes from it).
    await test_db["ocr.files"].update_one({"filename": f"{doc}_text"}, {"$set": {"uploadDate": datetime(2026, 1, 2)}})
    return {"doc": str(doc), "exec": str(exec_id), "rev": str(rev), "files": files}


def _store():
    return ad.blobstore.get_store(ad.common.get_analytiq_client())


async def _gridfs_count(test_db) -> int:
    return sum([await test_db[f"{b}.files"].count_documents({}) for b in ad.blobstore.GRIDFS_BUCKETS])


@pytest.mark.asyncio
async def test_migrate_copies_gridfs_with_rows_and_leaves_gridfs(test_db):
    corpus = await _gridfs_corpus(test_db)
    store = _store()
    report = await mig.migrate_from_gridfs(test_db, store)
    assert report.ok and report.copied == 6 and report.orphans == ["files/orphan.pdf"]
    assert await _gridfs_count(test_db) == 7  # GridFS untouched

    aq = ad.common.get_analytiq_client()
    for (bucket, key), (data, meta) in corpus["files"].items():
        row = await ad.blobstore.find_blob(test_db, bucket, key)
        if key == "orphan.pdf":
            assert row is None
            continue
        assert row["team_id"] == TEST_TEAM_ID and row["sha256"] == sha256_hex(data) and row["metadata"] == meta
        assert await store.get(row["_id"]) == data
        assert (await ad.blobstore.read_blob(aq, bucket, key))["blob"] == data
    doc = corpus["doc"]
    assert (await ad.blobstore.find_blob(test_db, "files", f"{doc}.pdf"))["_id"].endswith(f"/docs/{doc}/{doc}.pdf")
    # The GridFS date is kept: the OCR date shown to users.
    assert (await ad.ocr.get_ocr_metadata(aq, doc))["ocr_date"].replace(tzinfo=None) == datetime(2026, 1, 2)


@pytest.mark.asyncio
async def test_migrate_again_copies_only_what_is_new(test_db):
    corpus = await _gridfs_corpus(test_db)
    store = _store()
    await mig.migrate_from_gridfs(test_db, store)
    again = await mig.migrate_from_gridfs(test_db, store)
    assert again.copied == 0 and again.skipped == 6

    # A file written to GridFS later (an older release still running) is copied by the next run.
    aq = ad.common.get_analytiq_client()
    await ad.mongodb.save_blob_async(aq, bucket="ocr", key=f"{corpus['doc']}_text_page_0", blob=b"p0", metadata={})
    third = await mig.migrate_from_gridfs(test_db, store, buckets=("ocr",))
    assert third.copied == 1 and third.skipped == 2


@pytest.mark.asyncio
async def test_migrate_never_overwrites_what_the_app_wrote_since(test_db):
    corpus = await _gridfs_corpus(test_db)
    aq = ad.common.get_analytiq_client()
    await ad.ocr.save_ocr_text(aq, corpus["doc"], "newer text", metadata={"n_pages": 2}, team_id=TEST_TEAM_ID)
    report = await mig.migrate_from_gridfs(test_db, _store(), buckets=("ocr",))
    assert report.copied == 1 and report.skipped == 1
    assert await ad.ocr.get_ocr_text(aq, corpus["doc"]) == "newer text"


@pytest.mark.asyncio
async def test_migrate_dry_run_changes_nothing(test_db):
    await _gridfs_corpus(test_db)
    report = await mig.migrate_from_gridfs(test_db, _store(), dry_run=True)
    assert report.copied == 6 and report.copied_bytes > 0 and report.orphan_count == 1
    assert await test_db.blobs.count_documents({}) == 0


@pytest.mark.asyncio
async def test_a_copy_that_does_not_verify_is_not_recorded(test_db, monkeypatch):
    await _gridfs_corpus(test_db)
    store = _store()

    async def wrong_sha256(_key):
        return "0" * 64

    monkeypatch.setattr(store, "sha256", wrong_sha256)
    report = await mig.migrate_from_gridfs(test_db, store, buckets=("flow_pins",))
    assert not report.ok and report.copied == 0 and "differs" in report.failures[0]
    assert await test_db.blobs.count_documents({}) == 0  # the next run tries again


@pytest.mark.asyncio
async def test_purge_gridfs_deletes_only_what_the_store_holds(test_db):
    corpus = await _gridfs_corpus(test_db)
    store = _store()
    await mig.migrate_from_gridfs(test_db, store, buckets=("files", "ocr", "flow_blobs"))  # not the pins

    report = await mig.purge_gridfs(test_db, store)
    assert report.deleted == 5 and report.left == 2  # the uncopied pin, the orphan
    assert report.orphans == ["files/orphan.pdf"] and report.failure_count == 1  # the pin: not copied
    assert await _gridfs_count(test_db) == 2
    assert not report.dropped_collections  # GridFS is not empty yet
    aq = ad.common.get_analytiq_client()
    pin = f"pin/{corpus['rev']}/n1/0/0/data/p.pdf"
    assert await test_db["flow_pins.files"].count_documents({"filename": pin}) == 1  # not copied: kept
    assert await ad.blobstore.read_blob(aq, "flow_pins", pin) is None  # the app does not read GridFS


@pytest.mark.asyncio
async def test_purge_gridfs_with_orphans_empties_it_and_the_app_stops_reading_it(test_db):
    await _gridfs_corpus(test_db)
    store = _store()
    await mig.migrate_from_gridfs(test_db, store)
    plan = await mig.purge_gridfs(test_db, store, orphans=True, dry_run=True)
    assert plan.deleted == 7 and await _gridfs_count(test_db) == 7  # a dry run deletes nothing

    report = await mig.purge_gridfs(test_db, store, orphans=True)
    assert report.ok and report.deleted == 7 and "files.files" in report.dropped_collections
    assert (await test_db.blobstore_state.find_one({"_id": "gridfs"}))["purged_at"] is not None
    assert (await mig.gridfs_status(test_db))["purged_at"] is not None

    # The app does not read GridFS, even for a file written there afterwards.
    aq = ad.common.get_analytiq_client()
    await ad.mongodb.save_blob_async(aq, bucket="files", key="late.pdf", blob=b"x", metadata={})
    assert await ad.blobstore.read_blob(aq, "files", "late.pdf") is None


@pytest.mark.asyncio
async def test_purge_gridfs_keeps_a_file_whose_copy_is_gone(test_db):
    await _gridfs_corpus(test_db)
    store = _store()
    await mig.migrate_from_gridfs(test_db, store, buckets=("flow_blobs",))
    row = await test_db.blobs.find_one({"bucket": "flow_blobs"})
    await store.delete(row["_id"])  # the copy is gone from the store
    report = await mig.purge_gridfs(test_db, store, buckets=("flow_blobs",))
    assert report.deleted == 0 and report.left == 1 and "differs" in report.failures[0]


@pytest.mark.asyncio
async def test_gridfs_status(test_db):
    await _gridfs_corpus(test_db)
    await mig.migrate_from_gridfs(test_db, _store(), buckets=("ocr",))
    st = await mig.gridfs_status(test_db)
    assert st["purged_at"] is None
    assert st["buckets"]["ocr"] == {"files": 2, "copied": 2, "orphans": 0, "left": 0}
    assert st["buckets"]["files"] == {"files": 3, "copied": 0, "orphans": 1, "left": 2}


# -- between stores -------------------------------------------------------------------------


@pytest.fixture
def local_store(tmp_path, monkeypatch):
    """A local disk for the same environment as the store in use."""
    import os

    return ad.blobstore.make_local_store(str(tmp_path / "blobs"), env_name=os.environ["ENV"])


@pytest.mark.asyncio
async def test_migrate_between_stores_copies_every_row_and_lists_orphans(test_db, local_store):
    aq = ad.common.get_analytiq_client()
    s3 = _store()
    doc = str(ObjectId())  # the default bucket is shared by the session's tests: fresh keys
    rows = [
        await ad.blobstore.registry.save_blob(test_db, local_store, team_id=TEST_TEAM_ID, bucket="ocr",
                                              key=f"{doc}_{part}", data=data)
        for part, data in (("json", b"{}"), ("text", b"t"))
    ]
    await local_store.put(f"{local_store.prefix}teams/{TEST_TEAM_ID}/docs/x/stray.bin", b"?")

    report = await mig.migrate_between_stores(test_db, local_store, s3)
    assert report.ok and report.copied == 2 and report.orphan_count == 1
    for row in rows:
        assert await s3.get(row["_id"]) == await local_store.get(row["_id"])
    assert await mig.migrate_between_stores(test_db, local_store, s3) == mig.Report(skipped=2, orphans=report.orphans, orphan_count=1)

    st = await mig.store_status(test_db, local_store, s3)
    assert st == {"files": 3, "with_row": 2, "in_store": 2, "orphans": 1}
    # After switching to S3 the old disk is purged; orphans stay unless asked.
    purged = await mig.purge_store(test_db, local_store, s3)
    assert purged.deleted == 2 and purged.left == 1
    assert [k async for k in local_store.iter_keys(local_store.prefix)] == [f"{local_store.prefix}teams/{TEST_TEAM_ID}/docs/x/stray.bin"]
    assert (await mig.purge_store(test_db, local_store, s3, orphans=True)).deleted == 1
    assert aq is not None


@pytest.mark.asyncio
async def test_migrate_between_stores_checks_the_source_against_its_row(test_db, local_store):
    row = await ad.blobstore.registry.save_blob(test_db, local_store, team_id=TEST_TEAM_ID, bucket="ocr",
                                                key=f"{ObjectId()}_json", data=b"{}")
    await local_store.put(row["_id"], b"changed behind the row's back")
    report = await mig.migrate_between_stores(test_db, local_store, _store())
    assert not report.ok and "differs from its row" in report.failures[0]


@pytest.mark.asyncio
async def test_the_same_store_or_another_environment_is_refused(test_db, local_store, tmp_path):
    with pytest.raises(BlobStoreError, match="same store"):
        await mig.migrate_between_stores(test_db, _store(), _store())
    other_env = ad.blobstore.make_local_store(str(tmp_path / "other"), env_name="prod")
    with pytest.raises(BlobStoreError, match="different environments"):
        await mig.migrate_between_stores(test_db, other_env, _store())
    with pytest.raises(BlobStoreError, match="only its orphans"):
        await mig.purge_store(test_db, _store(), _store())  # the store in use: orphans only


# -- the command line -----------------------------------------------------------------------


async def _cli(*argv: str) -> int:
    return await cli._run(cli._parser().parse_args(list(argv)))


@pytest.mark.asyncio
async def test_the_command_line(test_db, capsys, monkeypatch):
    await _gridfs_corpus(test_db)
    with pytest.raises(SystemExit):
        cli._parser().parse_args(["migrate", "--from", "gridfs"])  # --to is required
    assert await _cli("migrate", "--from", "gridfs", "--to", "s3", "--dry-run") == 0
    assert await test_db.blobs.count_documents({}) == 0
    assert await _cli("migrate", "--from", "gridfs", "--to", "s3") == 0
    out = capsys.readouterr().out
    assert "copied 6 file(s)" in out and "1 orphan(s)" in out and "files/orphan.pdf" in out

    assert await _cli("status") == 0
    assert "3 in GridFS: 2 copied, 0 left, 1 orphans" in capsys.readouterr().out

    monkeypatch.setattr("builtins.input", lambda _q: "n")
    assert await _cli("purge", "--from", "gridfs") == 1  # asked, and declined
    assert await _gridfs_count(test_db) == 7

    def no_terminal(_q):
        raise EOFError

    monkeypatch.setattr("builtins.input", no_terminal)
    assert await _cli("purge", "--from", "gridfs") == 1  # nobody to answer: cancelled
    assert await _gridfs_count(test_db) == 7
    monkeypatch.setattr("builtins.input", lambda _q: "y")
    assert await _cli("purge", "--from", "gridfs", "--bucket", "files") == 0
    assert await _gridfs_count(test_db) == 5  # the two copied document files

    def not_asked(_q):
        raise AssertionError("--yes asks nothing")

    monkeypatch.setattr("builtins.input", not_asked)
    assert await _cli("purge", "--from", "gridfs", "--yes") == 0
    assert await _gridfs_count(test_db) == 1  # the orphan stays
    out = capsys.readouterr().out
    assert "deleted 2 file(s)" in out and "deleted 4 file(s)" in out  # the files bucket, then the rest



# -- orphans in the store in use ------------------------------------------------------------


async def _store_in_use_with_orphans(test_db):
    """The store in use with a document's file (a row), a file being written (a pending row) and
    two files no row refers to (an interrupted setup check)."""
    store = _store()
    doc = str(ObjectId())
    kept = await ad.blobstore.registry.save_blob(test_db, store, team_id=TEST_TEAM_ID, bucket="ocr",
                                                 key=f"{doc}_json", data=b"{}")
    writing = store.ocr_key(TEST_TEAM_ID, doc, "text")
    await test_db.blobs.insert_one({"_id": writing, "bucket": "ocr", "key": f"{doc}_text", "state": "pending",
                                    "pending": {"at": datetime.now()}})
    await store.put(writing, b"t")
    orphans = [f"{store.prefix}setup-check/{ObjectId()}", f"{store.prefix}setup-check/{ObjectId()}"]
    for key in orphans:
        await store.put(key, b"DocRouter blob store check")
    return store, kept["_id"], writing, orphans


@pytest.mark.asyncio
async def test_purge_orphans_in_the_store_in_use(test_db, monkeypatch):
    store, kept, writing, orphans = await _store_in_use_with_orphans(test_db)
    # Just written: too recent to be sure nothing is writing them.
    recent = await mig.purge_store(test_db, store, store, orphans=True)
    assert recent.deleted == 0 and recent.left >= 2
    monkeypatch.setattr(mig, "ORPHAN_MIN_AGE_SECS", -60)  # as if they were an hour old

    plan = await mig.purge_store(test_db, store, store, orphans=True, dry_run=True)
    assert set(orphans) <= set(plan.orphans) and await store.stat(orphans[0]) is not None
    report = await mig.purge_store(test_db, store, store, orphans=True)
    for key in orphans:
        assert await store.stat(key) is None
    # Files a row refers to, stored or being written, are never touched.
    assert await store.get(kept) == b"{}" and await store.get(writing) == b"t"
    assert kept not in report.orphans and writing not in report.orphans


@pytest.mark.asyncio
async def test_purge_orphans_in_use_from_the_command_line(test_db, monkeypatch, capsys):
    store, kept, writing, orphans = await _store_in_use_with_orphans(test_db)
    monkeypatch.setattr(mig, "ORPHAN_MIN_AGE_SECS", -60)
    assert await _cli("purge", "--from", "s3") == 1  # the store in use: --orphans needed
    assert "only its orphans can be purged" in capsys.readouterr().out

    asked = []
    monkeypatch.setattr("builtins.input", lambda q: asked.append(q) or "n")
    assert await _cli("purge", "--from", "s3", "--orphans") == 1
    assert asked and "Delete" in asked[0] and await store.stat(orphans[0]) is not None
    monkeypatch.setattr("builtins.input", lambda _q: "y")
    assert await _cli("purge", "--from", "s3", "--orphans") == 0
    assert "is the store in use" in capsys.readouterr().out
    assert all([await store.stat(k) is None for k in orphans])
    assert await store.get(kept) == b"{}"
