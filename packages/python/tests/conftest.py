import pytest
import os
import sys
import uuid
import warnings
import pytest_asyncio
from datetime import datetime, UTC
from bson import ObjectId
from fastapi.testclient import TestClient
from fastapi.security import HTTPAuthorizationCredentials
from filelock import FileLock
from unittest.mock import AsyncMock, patch
import motor.motor_asyncio

# Set up the path first, before other imports
cwd = os.path.dirname(os.path.abspath(__file__))
sys.path.append(f"{cwd}/..")
# Ensure SDK src is importable without editable install
sdk_src_path = os.path.normpath(os.path.join(cwd, "../sdk/src"))
if os.path.isdir(sdk_src_path) and sdk_src_path not in sys.path:
    sys.path.append(sdk_src_path)

# Now import the FastAPI app and dependencies
from app.main import app, security
from app.auth import get_current_user, get_admin_user
from app.models import User
from app.routes.payments import init_payments, sync_payments_customer
from worker.worker import main as worker_main
import analytiq_data as ad

from tests.conftest_utils import (
    TEST_USER_ID,
    TEST_TEAM_ID,
    TEST_USER
)
from tests.mongo_test_support import (
    clear_all_documents,
    drop_all_collections,
    ensure_runtime_indexes_for_new_collections,
    is_index_reconcile_test,
    mongo_client_kwargs,
    reset_index_tracking,
)

# Define pytest configuration
pytest_plugins = ["pytest_asyncio"]

# Set default asyncio fixture scope
def pytest_addoption(parser):
    parser.addini(
        "asyncio_default_fixture_loop_scope",
        help="default scope for asyncio fixtures",
        default="session",
    )


@pytest_asyncio.fixture(scope="session", autouse=True)
async def _close_motor_clients_after_session():
    """Release shared Motor pools once per worker session (not per test)."""
    yield
    await ad.mongodb.close_shared_async_client()


@pytest.fixture(scope="session")
def worker_db_name():
    """
    One database name per xdist worker (pytest_gw0, …) or per session without xdist.

    Sets ENV for analytiq_client for the whole worker/session.
    """
    worker_id = os.environ.get("PYTEST_XDIST_WORKER")
    if worker_id:
        db_name = f"pytest_{worker_id}"
    else:
        # Short: ENV also starts every blob store key (at most 32 characters).
        db_name = f"pytest_{uuid.uuid4().hex[:8]}"

    os.environ["ENV"] = db_name
    os.environ["STRIPE_SECRET_KEY"] = ""
    os.environ["STRIPE_WEBHOOK_SECRET"] = ""
    os.environ["MONGODB_MAX_POOL_SIZE"] = "10"
    os.environ["MONGODB_MIN_POOL_SIZE"] = "0"

    return db_name


@pytest.fixture(scope="session")
def unique_db_name(worker_db_name):
    """Alias kept for fixtures/tests that reference unique_db_name."""
    return worker_db_name


@pytest_asyncio.fixture(scope="session")
async def mongo_test_client(worker_db_name):
    """Single Motor client per worker/session — avoids connection storms under xdist."""
    mongo_uri = os.environ["MONGODB_URI"]
    client = motor.motor_asyncio.AsyncIOMotorClient(mongo_uri, **mongo_client_kwargs(mongo_uri))
    try:
        yield client
    finally:
        if worker_db_name.startswith("pytest_"):
            await client.drop_database(worker_db_name)
        client.close()


@pytest_asyncio.fixture(scope="session")
async def session_test_db(mongo_test_client, worker_db_name):
    """Shared database handle for the worker/session (schema persists across tests)."""
    return mongo_test_client[worker_db_name]


async def _seed_default_team_and_user(db) -> None:
    await db.users.insert_one({
        "_id": ObjectId(TEST_USER_ID),
        "email": "test@example.com",
        "name": "Test User",
        "system_role": "sysadmin",
        "email_verified": True,
        "has_password": True,
        "created_at": datetime.now(UTC),
    })
    await db.teams.insert_one({
        "_id": ObjectId(TEST_TEAM_ID),
        "name": "Test Team",
        "members": [{
            "user_id": TEST_USER_ID,
            "permission_group_ids": ["admin"],
        }],
        "type": "business",
        "created_at": datetime.now(UTC),
        "updated_at": datetime.now(UTC),
    })
    await sync_payments_customer(db, TEST_TEAM_ID)


@pytest_asyncio.fixture
async def test_db(session_test_db, worker_db_name, request):
    """
    Per-test data reset on a worker-scoped database.

    Normal tests: delete_all documents (indexes preserved), then cheap ensure_runtime_indexes.
    Index-reconcile tests: drop collections so reconcile tests control schema from scratch.
    """
    db = session_test_db

    if not worker_db_name.startswith("pytest_"):
        raise ValueError(f"Test is not using the test database! ENV={os.environ['ENV']}")

    if is_index_reconcile_test(request.node):
        await drop_all_collections(db)
        reset_index_tracking(worker_db_name)
    else:
        await clear_all_documents(db)

    await init_payments(db)
    await _seed_default_team_and_user(db)

    if not is_index_reconcile_test(request.node):
        await ensure_runtime_indexes_for_new_collections(db, worker_db_name)

    yield db


def _session_token(user_id: str, email: str) -> str:
    from app.session_jwt import mint_session_jwt

    return mint_session_jwt(user_id=user_id, user_name=email.split("@")[0], email=email)


@pytest_asyncio.fixture
async def team_and_users(test_db):
    """
    Create a team, an admin, a member, and a non-member user, and generate tokens for each.
    Returns a dict with user/team info and tokens.
    """
    from app.main import app
    import secrets

    # Create users
    admin_id = str(ObjectId())
    member_id = str(ObjectId())
    outsider_id = str(ObjectId())

    await test_db.users.insert_many([
        {
            "_id": ObjectId(admin_id),
            "email": "team-admin@example.com",
            "name": "Team Admin",
            "email_verified": True,
            "has_password": True,
            "created_at": datetime.now(UTC)
        },
        {
            "_id": ObjectId(member_id),
            "email": "team-member@example.com",
            "name": "Team Member",
            "email_verified": True,
            "has_password": True,
            "created_at": datetime.now(UTC)
        },
        {
            "_id": ObjectId(outsider_id),
            "email": "team-outsider@example.com",
            "name": "Not In Team",
            "email_verified": True,
            "has_password": True,
            "created_at": datetime.now(UTC)
        }
    ])

    # Create team with admin and member
    team_id = str(ObjectId())
    await test_db.teams.insert_one({
        "_id": ObjectId(team_id),
        "name": "Test Team For Auth",
        "members": [
            {"user_id": admin_id, "permission_group_ids": ["admin"]},
            {"user_id": member_id, "permission_group_ids": ["builder"]},
        ],
        "type": "business",
        "created_at": datetime.now(UTC),
        "updated_at": datetime.now(UTC)
    })

    await sync_payments_customer(test_db, team_id)

    # Helper to create a token for a user
    async def create_token(user_id, team_id, name):
        if team_id is None:
            # Account-level token
            token = f"acc_{secrets.token_urlsafe(32)}"
        else:
            # Team-level token
            token = f"doc_team_{secrets.token_urlsafe(32)}"
        token_doc = {
            "user_id": user_id,
            "team_id": team_id,
            "name": name,
            "token": ad.crypto.encrypt_secret(token),
            "fingerprint": ad.crypto.fingerprint_secret(token),
            "created_at": datetime.now(UTC),
            "lifetime": 30
        }
        await test_db.access_tokens.insert_one(token_doc)
        return token

    # Create team-level tokens (backward compatibility - existing tests use these)
    admin_token = await create_token(admin_id, team_id, "admin-token")
    member_token = await create_token(member_id, team_id, "member-token")
    outsider_token = await create_token(outsider_id, team_id, "outsider-token")
    
    # Create account-level tokens (for /v0/account/* endpoints)
    admin_account_token = await create_token(admin_id, None, "admin-account-token")
    member_account_token = await create_token(member_id, None, "member-account-token")
    outsider_account_token = await create_token(outsider_id, None, "outsider-account-token")

    return {
        "team_id": team_id,
        # account_token: account-level tokens work for sysadmins only (none of these users is one);
        # session_token: a browser-session JWT, how non-sysadmins call account APIs.
        "admin": {"id": admin_id, "token": admin_token, "account_token": admin_account_token,
                  "session_token": _session_token(admin_id, "team-admin@example.com")},
        "member": {"id": member_id, "token": member_token, "account_token": member_account_token,
                   "session_token": _session_token(member_id, "team-member@example.com")},
        "outsider": {"id": outsider_id, "token": outsider_token, "account_token": outsider_account_token,
                     "session_token": _session_token(outsider_id, "team-outsider@example.com")}
    }

@pytest.fixture
def mock_auth():
    """Set up and tear down authentication mocking"""
    # Create proper credentials object
    mock_credentials = HTTPAuthorizationCredentials(
        scheme="Bearer",
        credentials="test_token"
    )

    # Override authentication dependencies
    app.dependency_overrides = {
        security: lambda: mock_credentials,
        get_current_user: lambda: TEST_USER,
        get_admin_user: lambda: TEST_USER  # Also mock the admin user dependency
    }
    
    yield
    
    # Clean up
    app.dependency_overrides.clear() 

@pytest_asyncio.fixture
async def setup_test_models(test_db):
    """Set up test LLM models in the database"""
    # Check if the providers already exist
    providers = await test_db.llm_providers.find({}).to_list(None)
    if providers:
        return  # Providers already set up
        
    import analytiq_data as ad
    
    # Add test provider
    test_provider = {
        "name": "OpenAI",
        "display_name": "OpenAI",
        "litellm_provider": "openai",
        "litellm_models_available": ["gpt-4o-mini", "gpt-4o"],
        "litellm_models_enabled": ["gpt-4o-mini", "gpt-4o"],
        "enabled": True,
        "token": ad.crypto.encrypt_secret("test-token"),
        "token_created_at": datetime.now(UTC)
    }
    
    await test_db.llm_providers.insert_one(test_provider)


# Blob store and AWS settings a developer's shell or .env may hold: a test never reaches the real
# bucket, disk or AWS account (docs/blob_storage_backend_plan.md, Tests).
_ISOLATED_ENV = (
    "BLOB_BACKEND",
    "LOCAL_BLOB_ROOT",
    "S3_ENDPOINT_URL",
    "AWS_S3_BUCKET_NAME",
    "AWS_S3_SSE",
    "AWS_S3_SSE_KMS_KEY_ID",
    "AWS_PROFILE",
    "AWS_SESSION_TOKEN",
)


@pytest.fixture(autouse=True)
def _reset_gridfs_retired_cache():
    """The app caches whether GridFS was purged, per database name; every test's data is new."""
    ad.blobstore.files._gridfs_retired.clear()
    yield
    ad.blobstore.files._gridfs_retired.clear()


@pytest.fixture(scope="session")
def moto_s3_endpoint():
    """An S3 API on localhost (moto's server: the async S3 client needs a real endpoint)."""
    from moto.server import ThreadedMotoServer

    server = ThreadedMotoServer(ip_address="127.0.0.1", port=0, verbose=False)
    server.start()
    host, port = server.get_host_and_port()
    yield f"http://{host}:{port}"
    server.stop()


def _create_moto_bucket(endpoint: str, bucket: str) -> None:
    import boto3

    boto3.client(
        "s3",
        endpoint_url=endpoint,
        region_name="us-east-1",
        aws_access_key_id="testing",
        aws_secret_access_key="testing",
    ).create_bucket(Bucket=bucket)


@pytest.fixture(scope="session")
def default_blob_bucket(moto_s3_endpoint):
    """The bucket every test's app writes its files to (one per test process)."""
    bucket = f"docrouter-test-{uuid.uuid4().hex[:12]}"
    _create_moto_bucket(moto_s3_endpoint, bucket)
    return bucket


@pytest.fixture(autouse=True)
def isolated_blob_store_env(monkeypatch, tmp_path, moto_s3_endpoint, default_blob_bucket):
    """No test reaches the real bucket, disk or AWS account: the blob store and AWS settings a
    developer's shell or .env may hold are replaced by an S3 store on the moto server."""
    for name in _ISOLATED_ENV:
        monkeypatch.delenv(name, raising=False)
    # Dummy credentials and empty AWS config files: botocore never finds the developer's.
    (tmp_path / "aws_config").write_text("")
    (tmp_path / "aws_credentials").write_text("")
    monkeypatch.setenv("AWS_CONFIG_FILE", str(tmp_path / "aws_config"))
    monkeypatch.setenv("AWS_SHARED_CREDENTIALS_FILE", str(tmp_path / "aws_credentials"))
    monkeypatch.setenv("AWS_ACCESS_KEY_ID", "testing")
    monkeypatch.setenv("AWS_SECRET_ACCESS_KEY", "testing")
    monkeypatch.setenv("AWS_DEFAULT_REGION", "us-east-1")
    # The app's blob store: S3 on the moto server.
    monkeypatch.setenv("BLOB_BACKEND", "s3")
    monkeypatch.setenv("AWS_S3_BUCKET_NAME", default_blob_bucket)
    monkeypatch.setenv("S3_ENDPOINT_URL", moto_s3_endpoint)
    yield


@pytest.fixture
def s3_blob_bucket(moto_s3_endpoint, monkeypatch):
    """A fresh bucket on the moto server, with the S3 store pointed at it."""
    bucket = f"docrouter-test-{uuid.uuid4().hex[:12]}"
    monkeypatch.setenv("S3_ENDPOINT_URL", moto_s3_endpoint)
    _create_moto_bucket(moto_s3_endpoint, bucket)
    return bucket


@pytest.fixture(params=["s3", "local"])
def blob_store(request, tmp_path):
    """The store on each backend: S3 (moto) and a local disk under ``tmp_path``."""
    if request.param == "s3":
        bucket = request.getfixturevalue("s3_blob_bucket")
        return ad.blobstore.make_s3_store(None, bucket=bucket, env_name="pytest-blob", encryption={})
    return ad.blobstore.make_local_store(str(tmp_path / "blobs"), env_name="pytest-blob")


@pytest.fixture(autouse=True)
def mock_search_index_commands(request):
    """Optionally skip real search-index commands (mongot) during tests.

    By default, tests use real mongot index creation. Set `MOCK_SEARCH_INDEX_COMMANDS=1`
    to re-enable the lightweight mocking (useful when mongot is unavailable).
    """
    enabled = os.environ.get("MOCK_SEARCH_INDEX_COMMANDS", "").strip().lower() in {
        "1",
        "true",
        "yes",
        "on",
    }
    if not enabled:
        yield
        return

    _MOCKED = frozenset(
        {"createSearchIndexes", "dropSearchIndex", "updateSearchIndex", "listSearchIndexes"}
    )
    original_command = motor.motor_asyncio.AsyncIOMotorDatabase.command

    async def fake_command(self, command, *args, **kwargs):
        if isinstance(command, dict):
            name = next(iter(command), "")
            if name in _MOCKED:
                if name == "listSearchIndexes":
                    return {"cursor": {"firstBatch": [], "id": 0}}
                return {"ok": 1}
        return await original_command(self, command, *args, **kwargs)

    with patch.object(motor.motor_asyncio.AsyncIOMotorDatabase, "command", fake_command):
        # createSearchIndexes is a no-op here; $vectorSearch would fail without a real mongot index
        with patch(
            "app.routes.knowledge_bases.wait_for_vector_index_ready",
            new=AsyncMock(return_value=None),
        ):
            yield
