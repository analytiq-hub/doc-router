"""Kept tags: the documents each kept tag keeps indexed (delta's ``tests/test_kb_kept.py``, on MongoDB:
docs/knowledge_base_scope_plan.md). Nothing is embedded here: pinning queues ``kb_index`` jobs, and the
tests read the pins and the queue."""

from datetime import UTC, datetime, timedelta

import pytest
from bson import ObjectId

import analytiq_data as ad
from analytiq_data.kb import KbConfig
from analytiq_data.kb.kept import kb_for_tags, kept_summary, preview, rebalance, tags_changed
from tests.conftest_utils import TEST_TEAM_ID, client, get_auth_headers, get_token_headers

pytestmark = pytest.mark.ci

T0 = datetime(2026, 1, 1, tzinfo=UTC)


def _client():
    return ad.common.get_analytiq_client()


async def _tag(test_db, name="kept", team_id=TEST_TEAM_ID) -> str:
    return str((await test_db.tags.insert_one({"team_id": team_id, "name": name})).inserted_id)


async def _doc(test_db, tag: str | None, pages: int, *, day: int = 0, team_id=TEST_TEAM_ID, pdf=True, ocr=False) -> str:
    doc_id = ObjectId()
    tags = [tag] if tag else []
    await test_db.docs.insert_one(
        {
            "_id": doc_id,
            "team_id": team_id,
            "user_file_name": "d.pdf",
            "mongo_file_name": f"{doc_id}.pdf",
            "pdf_file_name": f"{doc_id}.pdf" if pdf else None,
            "upload_date": T0,
            "tag_ids": tags,
            "tag_dates": {t: T0 + timedelta(days=day) for t in tags},
            "page_count": pages,
        }
    )
    if ocr:
        await ad.ocr.save_ocr_json(_client(), str(doc_id), {"pages": [{"index": 0, "markdown": "x"}]}, metadata={"ocr_type": "mistral"})
    return str(doc_id)


async def _keep(test_db, *kept, total=50_000, team_id=TEST_TEAM_ID):
    """Set the kept tags (``(tag_id, page_limit)``) and put the pins right."""
    cfg = {
        "kept_tags": [{"tag_id": t, "page_limit": limit} for t, limit in kept],
        "kept_total_page_limit": total,
        "kept_tag_page_limit": min(5_000, total),
    }
    await test_db.teams.update_one({"_id": ObjectId(team_id)}, {"$set": {"kb_config": cfg}})
    await rebalance(_client(), team_id)


async def _pinned(test_db, tag: str) -> set[str]:
    return set(await test_db.kb_pins.distinct("document_id", {"tag_id": tag}))


async def _queued(test_db) -> set[str]:
    return {m["msg"]["document_id"] async for m in test_db["queues.kb_index"].find({})}


@pytest.mark.asyncio
async def test_the_earliest_tagged_documents_that_fit_are_kept(test_db):
    tag = await _tag(test_db)
    a = await _doc(test_db, tag, 40, day=1)
    b = await _doc(test_db, tag, 50, day=2)  # does not fit after a: skipped
    c = await _doc(test_db, tag, 10, day=3)  # fits what is left
    await _keep(test_db, (tag, 60))
    assert await _pinned(test_db, tag) == {a, c}
    assert {a, c} <= await _queued(test_db) and b not in await _queued(test_db)


@pytest.mark.asyncio
async def test_a_document_larger_than_the_limit_waits_and_is_counted(test_db):
    tag = await _tag(test_db)
    big = await _doc(test_db, tag, 500)
    await _keep(test_db, (tag, 100))
    assert await _pinned(test_db, tag) == set()
    summary = await kept_summary(_client(), TEST_TEAM_ID, (await ad.kb.team_kb_config(_client(), TEST_TEAM_ID)))
    entry = summary["tags"][0]
    assert (entry["waiting_documents"], entry["too_large_documents"], entry["name"]) == (1, 1, "kept")
    assert big not in await _queued(test_db)


@pytest.mark.asyncio
async def test_a_page_freed_goes_to_the_next_that_fits(test_db):
    tag = await _tag(test_db)
    a = await _doc(test_db, tag, 60, day=1)
    b = await _doc(test_db, tag, 60, day=2)
    await _keep(test_db, (tag, 100))
    assert await _pinned(test_db, tag) == {a}
    await test_db.docs.update_one({"_id": ObjectId(a)}, {"$set": {"tag_ids": []}})
    await tags_changed(_client(), TEST_TEAM_ID, a, [tag], [])
    assert await _pinned(test_db, tag) == {b}


@pytest.mark.asyncio
async def test_a_smaller_limit_drops_the_latest_tagged_and_keeps_what_still_fits(test_db):
    tag = await _tag(test_db)
    a = await _doc(test_db, tag, 30, day=1)
    b = await _doc(test_db, tag, 30, day=2)
    c = await _doc(test_db, tag, 30, day=3)
    await _keep(test_db, (tag, 100))
    assert await _pinned(test_db, tag) == {a, b, c}
    await _keep(test_db, (tag, 65))
    assert await _pinned(test_db, tag) == {a, b}


@pytest.mark.asyncio
async def test_removing_a_tag_gives_the_room_to_that_tag_only(test_db):
    one, two = await _tag(test_db, "one"), await _tag(test_db, "two")
    a = await _doc(test_db, one, 50, day=1)
    waiting_one = await _doc(test_db, one, 50, day=2)
    waiting_two = await _doc(test_db, two, 50, day=1)
    await _keep(test_db, (one, 50), (two, 50), total=100)
    pinned_two = await _pinned(test_db, two)
    await test_db.docs.update_one({"_id": ObjectId(a)}, {"$set": {"tag_ids": []}})
    await tags_changed(_client(), TEST_TEAM_ID, a, [one], [])
    assert await _pinned(test_db, one) == {waiting_one}
    assert await _pinned(test_db, two) == pinned_two  # untouched
    assert waiting_two in pinned_two


@pytest.mark.asyncio
async def test_the_total_limit_counts_a_shared_document_once(test_db):
    one, two = await _tag(test_db, "one"), await _tag(test_db, "two")
    shared = ObjectId()
    await test_db.docs.insert_one(
        {"_id": shared, "team_id": TEST_TEAM_ID, "user_file_name": "d.pdf", "pdf_file_name": "x.pdf", "upload_date": T0,
         "tag_ids": [one, two], "tag_dates": {one: T0, two: T0}, "page_count": 80}
    )
    extra = await _doc(test_db, two, 20, day=5)
    await _keep(test_db, (one, 100), (two, 100), total=100)
    assert await _pinned(test_db, one) == {str(shared)}
    assert await _pinned(test_db, two) == {str(shared), extra}  # 80 counted once: 20 left for extra


@pytest.mark.asyncio
async def test_waiting_documents_tagged_earlier_come_before_a_new_one(test_db):
    tag = await _tag(test_db)
    a = await _doc(test_db, tag, 60, day=1)
    early = await _doc(test_db, tag, 40, day=2)
    await _keep(test_db, (tag, 60))
    assert await _pinned(test_db, tag) == {a}
    # a goes, and its room is freed with no rebalance
    await test_db.docs.delete_one({"_id": ObjectId(a)})
    await test_db.kb_pins.delete_many({"tag_id": tag, "document_id": a})
    new = await _doc(test_db, None, 40, day=9)
    await test_db.docs.update_one({"_id": ObjectId(new)}, {"$set": {"tag_ids": [tag]}})
    await tags_changed(_client(), TEST_TEAM_ID, new, [], [tag])
    assert await _pinned(test_db, tag) == {early}  # tagged earlier: it comes first; new does not fit


@pytest.mark.asyncio
async def test_a_tag_a_document_keeps_keeps_its_date(test_db):
    tag, other = await _tag(test_db, "kept"), await _tag(test_db, "other")
    doc = await _doc(test_db, tag, 1, day=1)
    await tags_changed(_client(), TEST_TEAM_ID, doc, [tag], [tag, other])
    dates = (await test_db.docs.find_one({"_id": ObjectId(doc)}))["tag_dates"]
    assert dates[tag].replace(tzinfo=UTC) == T0 + timedelta(days=1) and other in dates
    await tags_changed(_client(), TEST_TEAM_ID, doc, [tag, other], [tag])
    assert other not in (await test_db.docs.find_one({"_id": ObjectId(doc)}))["tag_dates"]


@pytest.mark.asyncio
async def test_a_document_still_being_converted_is_kept_once_it_has_pages(test_db):
    tag = await _tag(test_db)
    doc = await _doc(test_db, tag, 5, pdf=False)
    await _keep(test_db, (tag, 100))
    assert await _pinned(test_db, tag) == set()
    await test_db.docs.update_one({"_id": ObjectId(doc)}, {"$set": {"pdf_file_name": f"{doc}.pdf"}})
    await rebalance(_client(), TEST_TEAM_ID)
    assert await _pinned(test_db, tag) == {doc}


@pytest.mark.asyncio
async def test_the_kept_tags_are_put_right_when_documents_go_or_change(test_db):
    tag = await _tag(test_db)
    a = await _doc(test_db, tag, 40, day=1)
    b = await _doc(test_db, tag, 40, day=2)
    await _keep(test_db, (tag, 50))
    assert await _pinned(test_db, tag) == {a}
    await test_db.docs.delete_one({"_id": ObjectId(a)})
    await rebalance(_client(), TEST_TEAM_ID)
    assert await _pinned(test_db, tag) == {b}
    await test_db.docs.update_one({"_id": ObjectId(b)}, {"$set": {"page_count": 90}})  # grew past the limit
    await rebalance(_client(), TEST_TEAM_ID)
    assert await _pinned(test_db, tag) == set()


@pytest.mark.asyncio
async def test_another_teams_tags_are_not_kept_here(test_db):
    other_team = str(ObjectId())
    tag = await _tag(test_db, team_id=other_team)
    await _doc(test_db, tag, 5, team_id=other_team)
    await _keep(test_db, (tag, 100))
    assert await _pinned(test_db, tag) == set()


@pytest.mark.asyncio
async def test_the_preview_knows_what_is_read_already(test_db):
    tag = await _tag(test_db)
    await _doc(test_db, tag, 30, day=1, ocr=True)
    await _doc(test_db, tag, 20, day=2)
    await _doc(test_db, tag, 500, day=3)
    found = await preview(_client(), TEST_TEAM_ID, tag, 100, KbConfig())
    assert (found["pinned_documents"], found["waiting_documents"], found["too_large_documents"]) == (2, 1, 1)
    assert (found["ocr_documents"], found["ocr_pages"]) == (1, 20)  # the one with OCR is not read again
    assert found["confirmation_required"] is False


@pytest.mark.asyncio
async def test_kept_tags_routes(test_db, team_and_users):
    """Only an admin sets the kept tags; they are validated; a large OCR asks first; the OCR of a
    document with two kept tags is counted once; a kept tag cannot be deleted."""
    team_id = team_and_users["team_id"]
    admin = get_token_headers(team_and_users["admin"]["token"])
    member = get_token_headers(team_and_users["member"]["token"])
    one, two = await _tag(test_db, "one", team_id), await _tag(test_db, "two", team_id)
    shared = ObjectId()
    await test_db.docs.insert_one(
        {"_id": shared, "team_id": team_id, "user_file_name": "d.pdf", "pdf_file_name": "x.pdf", "upload_date": T0,
         "tag_ids": [one, two], "page_count": 150}
    )
    url = f"/v0/teams/{team_id}/knowledge/kept-tags"
    body = {"kept_tags": [{"tag_id": one, "page_limit": 1000}, {"tag_id": two, "page_limit": 1000}]}
    assert client.put(url, json=body, headers=member).status_code == 403
    bad = client.put(url, json={"kept_tags": [{"tag_id": str(ObjectId())}]}, headers=admin)
    assert bad.status_code == 400 and "Unknown tag" in bad.json()["detail"]
    r = client.put(url, json=body, headers=admin)
    assert r.status_code == 200 and r.json()["status"] == "saved"  # 150 pages, counted once: within 200
    assert r.json()["tags"][0]["pinned_documents"] == 1
    big = await _doc(test_db, one, 300, team_id=team_id)
    asked = client.put(url, json={**body, "kept_tags": body["kept_tags"]}, headers=admin)
    assert asked.json()["status"] == "confirmation_required" and asked.json()["ocr_pages"] == 450
    assert client.put(url, json={**body, "confirm": True}, headers=admin).json()["status"] == "saved"
    assert big in await _pinned(test_db, one)
    summary = client.get(url, headers=member)
    assert summary.status_code == 200 and {t["tag_id"] for t in summary.json()["tags"]} == {one, two}
    deleted = client.delete(f"/v0/teams/{team_id}/tags/{one}", headers=admin)
    assert deleted.status_code == 400
    preview_r = client.post(f"{url}/preview", json={"tag_id": two, "page_limit": 100}, headers=member)
    assert preview_r.status_code == 200 and preview_r.json()["waiting_documents"] == 1


@pytest.mark.asyncio
async def test_a_kept_document_is_not_evicted(test_db):
    tag = await _tag(test_db)
    doc = await _doc(test_db, tag, 5)
    await _keep(test_db, (tag, 100))
    long_ago = datetime.now(UTC) - timedelta(days=90)
    await test_db.kb_docs.update_one(
        {"_id": doc}, {"$set": {"status": "completed", "chunk_count": 3, "completed_at": long_ago}}, upsert=True
    )
    assert await ad.kb.service.evict(_client(), TEST_TEAM_ID, KbConfig()) == 0


@pytest.mark.asyncio
async def test_an_upload_with_a_kept_tag_is_pinned_and_queued(test_db, mock_auth):
    import base64

    import fitz

    tag = await _tag(test_db)
    await test_db.teams.update_one({"_id": ObjectId(TEST_TEAM_ID)}, {"$set": {"kb_config": {"kept_tags": [{"tag_id": tag}]}}})
    pdf = fitz.open()
    pdf.new_page()
    r = client.post(
        f"/v0/teams/{TEST_TEAM_ID}/documents",
        json={"documents": [{"name": "k.pdf", "content": base64.b64encode(pdf.tobytes()).decode(), "tag_ids": [tag]}]},
        headers=get_auth_headers(),
    )
    assert r.status_code == 200, r.text
    doc_id = r.json()["documents"][0]["document_id"]
    assert await _pinned(test_db, tag) == {doc_id} and doc_id in await _queued(test_db)
    assert await kb_for_tags(_client(), TEST_TEAM_ID, [doc_id], [tag]) == 0  # already pinned
