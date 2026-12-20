"""Unhandled errors are answered by the app (400 for a malformed ID, 500 otherwise).

Before: the exception reached uvicorn, which sent a 500 without "Connection: close" and closed the
socket, so the client's next request on that keep-alive connection failed with ECONNRESET.
"""

import pytest
from fastapi.testclient import TestClient

from app.main import app
from tests.conftest_utils import TEST_TEAM_ID, get_auth_headers

pytestmark = pytest.mark.ci  # uv run tests ci: representative fast sample


@pytest.mark.asyncio
async def test_malformed_id_is_400(test_db, mock_auth):
    c = TestClient(app)
    # What the SDK's llm.test.ts does: run an LLM on a document ID that is not an ObjectId.
    r = c.post(
        f"/v0/teams/{TEST_TEAM_ID}/llm/run/nonexistent",
        params={"prompt_revid": "6579a94b1f1d8f5a8e9c0999"},
        headers=get_auth_headers(),
    )
    assert r.status_code == 400, r.text
    assert "Invalid ID" in r.json()["detail"]


@pytest.mark.asyncio
async def test_unhandled_error_is_500_response(test_db):
    async def crash():
        raise RuntimeError("boom")

    app.add_api_route("/__test_crash", crash)
    try:
        # raise_server_exceptions stays on: the request must not raise into the client.
        r = TestClient(app).get("/__test_crash")
        assert r.status_code == 500
        assert r.json() == {"detail": "Internal Server Error"}
    finally:
        app.router.routes = [rt for rt in app.router.routes if getattr(rt, "path", None) != "/__test_crash"]
