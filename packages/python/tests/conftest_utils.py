import pytest
import os
import sys
import uuid
import pytest_asyncio
from datetime import datetime, UTC
import motor.motor_asyncio
from bson import ObjectId
from fastapi.testclient import TestClient
from fastapi.security import HTTPAuthorizationCredentials
from filelock import FileLock

# Set up the path first, before other imports
cwd = os.path.dirname(os.path.abspath(__file__))
sys.path.append(f"{cwd}/..")

# Now import the FastAPI app and dependencies
from app.main import app, security
from app.auth import get_current_user, get_admin_user
from app.models import User
import analytiq_data as ad

# Use a valid ObjectId format for user_id (24-character hex string)
TEST_USER_ID = "6579a94b1f1d8f5a8e9c0124"

# Common test data
TEST_USER = User(
    user_id=TEST_USER_ID,
    user_name="test@example.com",
    token_type="jwt"
)

# Use a valid ObjectId format (24-character hex string)
TEST_TEAM_ID = "6579a94b1f1d8f5a8e9c0123"

def setup_env():
    """Set up the environment variables for the tests"""
    os.environ["ENV"] = "pytest"
    # Only set MONGODB_URI if it's not already set (e.g., by GitHub Actions)
    # This allows CI to set directConnection=true in the URI
    if "MONGODB_URI" not in os.environ:
        os.environ["MONGODB_URI"] = "mongodb://localhost:27017"
    # >= 32 bytes so PyJWT HS256 does not warn about short HMAC keys in tests.
    os.environ["APP_SECRET"] = "test_secret_key_for_tests_32bytes_min!!"

# Set test environment variables
setup_env()

# Create a test client
client = TestClient(app)


def get_token_headers(token):
    return {
        "Authorization": f"Bearer {token}",
        "Content-Type": "application/json"
    }

def get_auth_headers():
    """Get authentication headers for test requests"""
    return {
        "Authorization": "Bearer test_token",
        "Content-Type": "application/json"
    }

def create_tagged_prompt(team_id: str, headers: dict | None = None, *, name: str = "Test Extraction Prompt") -> tuple[str, str]:
    """Create a tag and a prompt bound to it (no schema) through the API.

    Documents uploaded with the returned tag ID get this prompt (and OCR, which it needs) on
    upload. Returns ``(tag_id, prompt_revid)``.
    """
    import uuid

    headers = headers or get_auth_headers()
    tag = client.post(
        f"/v0/teams/{team_id}/tags",
        json={"name": f"test-tag-{uuid.uuid4().hex[:8]}", "color": "#3366FF"},
        headers=headers,
    )
    assert tag.status_code == 200, tag.text
    tag_id = tag.json()["id"]
    prompt = client.post(
        f"/v0/teams/{team_id}/prompts",
        json={"name": f"{name} {uuid.uuid4().hex[:8]}", "content": "Extract the key fields of this document as JSON.",
              "model": "gpt-4o-mini", "tag_ids": [tag_id]},
        headers=headers,
    )
    assert prompt.status_code == 200, prompt.text
    return tag_id, prompt.json()["prompt_revid"]
