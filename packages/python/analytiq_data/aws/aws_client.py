import boto3
import botocore
import aiobotocore.session
from aiobotocore.credentials import (
    AioAssumeRoleCredentialFetcher,
    AioCredentials,
    AioDeferredRefreshableCredentials,
)
from botocore.config import Config
from botocore.credentials import AssumeRoleCredentialFetcher, DeferredRefreshableCredentials
from botocore.exceptions import ClientError
import logging
import os
import asyncio
import time
from contextlib import asynccontextmanager

import analytiq_data as ad

logger = logging.getLogger(__name__)

# One initialized AsyncAWSClient per (env, region) per process — avoids aiobotocore/aiohttp
# session churn when many flow OCR items run Textract in parallel.
# Init locks are retained for the process lifetime (few distinct env/region keys).
_async_aws_clients: dict[tuple[str, str], "AsyncAWSClient"] = {}
_async_aws_client_init_locks: dict[tuple[str, str], asyncio.Lock] = {}
# The stored AWS configuration each cached client was built from, and when it was last checked.
# A client is rebuilt when the configuration changes (System > AWS), so new keys, a new bucket or a
# switch to the instance role apply without restarting the backend or the worker.
_async_aws_client_fingerprints: dict[tuple[str, str], tuple] = {}
_async_aws_client_checked_at: dict[tuple[str, str], float] = {}
AWS_CONFIG_RECHECK_SECS = 30.0

class ServiceSession:
    """Opens async AWS service clients: ``client(name, **kwargs)`` returns an async context
    manager, as ``aioboto3.Session`` did. A thin wrapper over ``aiobotocore``'s ``AioSession``
    (aioboto3 pinned an aiobotocore/botocore too old for current LiteLLM)."""

    def __init__(self, aio_session: aiobotocore.session.AioSession, region_name: str):
        self.aio_session = aio_session
        self.region_name = region_name

    def client(self, service_name: str, **kwargs):
        kwargs.setdefault("region_name", self.region_name)
        return self.aio_session.create_client(service_name, **kwargs)


def static_key_session(region_name: str, access_key_id: str, secret_access_key: str) -> ServiceSession:
    aio_session = aiobotocore.session.AioSession()
    aio_session.set_config_variable("region", region_name)
    aio_session.set_credentials(access_key_id, secret_access_key)
    return ServiceSession(aio_session, region_name)


def default_chain_session(region_name: str) -> ServiceSession:
    """The botocore default credential chain: env vars, ~/.aws, EC2/ECS instance profile."""
    aio_session = aiobotocore.session.AioSession()
    aio_session.set_config_variable("region", region_name)
    return ServiceSession(aio_session, region_name)


async def get_s3_bucket_name(analytiq_client) -> str:
    """
    Get the S3 bucket name from database configuration or environment variable with fallback to default.
    
    Args:
        analytiq_client: Optional AnalytiqClient to check database configuration
        
    Returns:
        The S3 bucket name to use for AWS operations.
    """
    try:
        aws_config = await get_aws_config(analytiq_client)
        if aws_config.get("s3_bucket_name"):
            return aws_config["s3_bucket_name"]
    except Exception as e:
        logger.warning(f"Could not get S3 bucket name from database: {e}")
    return os.getenv("AWS_S3_BUCKET_NAME") or None

class SyncAWSClient:
    def __init__(self, analytiq_client, region_name: str = "us-east-1"):
        self.env = analytiq_client.env
        self.region_name = region_name
        self.analytiq_client = analytiq_client

    async def init(self):
        # Get the AWS keys
        aws_keys = await get_aws_config(self.analytiq_client)
        self.aws_access_key_id = aws_keys["aws_access_key_id"]
        self.aws_secret_access_key = aws_keys["aws_secret_access_key"]

        # Create the session
        self.user_session = boto3.Session(
            region_name=self.region_name,
            aws_access_key_id=self.aws_access_key_id,
            aws_secret_access_key=self.aws_secret_access_key
        )

        # It's possible that the AWS keys are not set, in which case
        # assuming the role will fail.
        # Initialize the AWS clients with neutral values, and set them only if the
        # credentials are valid.
        self.session = self.user_session
        self.s3 = None
        self.textract = None
        self.ses = None

        try:
            # Get the user's identity
            user_identity = self.user_session.client("sts").get_caller_identity()

            # Get the assume role ARN
            assume_role_arn = get_assume_role_arn(user_identity["Arn"])

            fetcher = AssumeRoleCredentialFetcher(
                client_creator=self.user_session.client,
                source_credentials=self.user_session.get_credentials(),
                role_arn=assume_role_arn,
            ) 
            botocore_session = botocore.session.Session()
            botocore_session._credentials = DeferredRefreshableCredentials(
                method='assume-role',
                refresh_using=fetcher.fetch_credentials
            )

            # Create the assumed role session
            self.session = boto3.Session(botocore_session=botocore_session)

            # Create the s3 client
            self.s3 = self.session.client("s3", region_name=self.region_name)
            self.s3_bucket_name = await get_s3_bucket_name(self.analytiq_client)

            # Create the textract client
            self.textract = self.session.client("textract", region_name=self.region_name)

        except Exception as e:
            logger.info(f"AWS credentials are not correct: {e}")
            logger.info("AWS client created with empty AWS credentials")

async def get_aws_client_sync(analytiq_client, region_name: str = "us-east-1") -> SyncAWSClient:
    """
    Get the SyncAWSClient.

    Args:
        analytiq_client: The AnalytiqClient.

    Returns:
        The SyncAWSClient.
    """
    aws_client = SyncAWSClient(analytiq_client, region_name)
    await aws_client.init()
    return aws_client

async def get_aws_config(analytiq_client) -> dict:
    """
    Get the AWS keys from ``cloud_config`` (type aws), with fallback to legacy ``aws_config``.

    Args:
        analytiq_client: The AnalytiqClient.

    Returns:
        The AWS keys.
    """
    from analytiq_data.cloud.cloud_config import get_aws_config_dict

    return await get_aws_config_dict(analytiq_client)

def get_assume_role_arn(user_arn: str) -> str:
    """
    Get the assume role ARN.

    Args:
        user_arn: The user ARN.

    Returns:
        The assume role ARN.
    """
    account_id = user_arn.split(":")[4]
    user_name = user_arn.split("/")[-1]
    account_name = user_name.split("-")[0]
    user_name_base = user_name.split("-")[1]
    return f"arn:aws:iam::{account_id}:role/{account_name}-{user_name_base}-role"

class AsyncAWSClient:
    """
    Async AWS client for S3, Textract, SES, etc.

    Two credential tracks:
    - Track A (config keys): ``aws_access_key_id`` / ``aws_secret_access_key`` from cloud
      config — static, used by Bedrock via litellm. Never rotated by assume-role refresh.
    - Track B (assumed role): ``AioDeferredRefreshableCredentials`` on a stable
      ``ServiceSession`` (aiobotocore) — used by ``client()`` for service API calls.

    When no static keys are configured, both tracks fall back to the boto3 default
    credential chain (env vars, shared config, EC2/ECS instance profile) — the
    instance role is used directly, with no assume-role hop.
    """

    def __init__(self, analytiq_client, region_name: str = "us-east-1"):
        self.env = analytiq_client.env
        self.region_name = region_name
        self.analytiq_client = analytiq_client
        self._session_lock = asyncio.Lock()

    async def init(self):
        aws_keys = await get_aws_config(self.analytiq_client)
        # Track A: static config keys (Bedrock / litellm)
        self.aws_access_key_id = aws_keys["aws_access_key_id"]
        self.aws_secret_access_key = aws_keys["aws_secret_access_key"]

        # Track B: async assume-role session for service clients
        self.assume_role_arn = None
        self._source_credentials = None
        self._source_aio_session = None
        self.assumed_role_credentials = None
        self._aio_session = None
        self.session = None
        self.s3_bucket_name = None

        if not self.aws_access_key_id or not self.aws_secret_access_key:
            # No static keys in cloud_config: try the boto3 default credential
            # chain (env vars, shared config, EC2/ECS instance profile) instead.
            await self._setup_default_chain_session()
            self.s3_bucket_name = await get_s3_bucket_name(self.analytiq_client)
            return

        try:
            await self._setup_assumed_role_session()
            self.s3_bucket_name = await get_s3_bucket_name(self.analytiq_client)

        except Exception as e:
            logger.error(f"AWS role assumption failed: {e}")
            logger.info("Async AWS client falling back to basic AWS credentials")
            self.session = static_key_session(
                self.region_name, self.aws_access_key_id, self.aws_secret_access_key
            )
            self.s3_bucket_name = await get_s3_bucket_name(self.analytiq_client)

    async def _setup_default_chain_session(self) -> None:
        """Use the boto3 default credential chain (instance profile, env vars, ~/.aws).

        Verifies the chain with one STS GetCallerIdentity call so a missing
        credential source fails loudly at init with a troubleshootable error,
        not deep inside the first S3/Textract call.
        """
        session = default_chain_session(self.region_name)
        try:
            async with session.client("sts") as sts_client:
                identity = await sts_client.get_caller_identity()
        except Exception as e:
            raise Exception(
                "AWS credentials not configured. No static access keys found in the "
                "cloud_config collection (set via Settings > Account > Development, or "
                "AWS_ACCESS_KEY_ID / AWS_SECRET_ACCESS_KEY in .env before first startup), "
                "and the boto3 default credential chain (env vars, ~/.aws/credentials, "
                f"EC2/ECS instance profile) yielded no usable credentials: {e}"
            ) from e
        logger.info(
            f"Async AWS client using default credential chain "
            f"(e.g. instance profile), identity: {identity['Arn']}"
        )
        self.session = session

    async def _resolve_assume_role_arn(self) -> str:
        """One-shot sync STS lookup for role ARN (off event loop)."""

        def _sync() -> str:
            session = boto3.Session(
                region_name=self.region_name,
                aws_access_key_id=self.aws_access_key_id,
                aws_secret_access_key=self.aws_secret_access_key,
            )
            identity = session.client("sts").get_caller_identity()
            return get_assume_role_arn(identity["Arn"])

        return await asyncio.to_thread(_sync)

    async def _setup_assumed_role_session(self) -> None:
        """Build a stable service session with async assume-role credentials."""
        self.assume_role_arn = await self._resolve_assume_role_arn()

        self._source_credentials = AioCredentials(
            access_key=self.aws_access_key_id,
            secret_key=self.aws_secret_access_key,
        )
        self._source_aio_session = aiobotocore.session.AioSession()
        self._source_aio_session.set_config_variable("region", self.region_name)
        self._source_aio_session.set_credentials(
            self.aws_access_key_id,
            self.aws_secret_access_key,
        )
        region_name = self.region_name
        source_aio_session = self._source_aio_session

        def _sts_client_creator(service_name, **kwargs):
            # AioAssumeRoleCredentialFetcher passes source keys into client_creator;
            # setdefaults are defense-in-depth if called without them.
            kwargs.setdefault("region_name", region_name)
            kwargs.setdefault("aws_access_key_id", self.aws_access_key_id)
            kwargs.setdefault("aws_secret_access_key", self.aws_secret_access_key)
            return source_aio_session.create_client(service_name, **kwargs)

        fetcher = AioAssumeRoleCredentialFetcher(
            client_creator=_sts_client_creator,
            source_credentials=self._source_credentials,
            role_arn=self.assume_role_arn,
        )
        self.assumed_role_credentials = AioDeferredRefreshableCredentials(
            method="assume-role",
            refresh_using=fetcher.fetch_credentials,
        )

        self._aio_session = aiobotocore.session.AioSession()
        self._aio_session.set_config_variable("region", self.region_name)
        self._bind_assumed_role_to_aio_session()

        await self.assumed_role_credentials.get_frozen_credentials()

        # Region is configured on _aio_session above; clients pick up the refreshable credentials.
        self.session = ServiceSession(self._aio_session, self.region_name)

    def _bind_assumed_role_to_aio_session(self) -> None:
        """Attach assumed-role credentials to the service AioSession.

        AioSession.set_credentials() only accepts static AioCredentials, not
        refreshable providers. aiobotocore's AssumeRoleProvider uses the same
        private ``_credentials`` slot for AioDeferredRefreshableCredentials.
        """
        self._aio_session._credentials = self.assumed_role_credentials

    async def _refresh_assumed_role_credentials(self, *, force: bool = False) -> None:
        """Refresh Track B assumed-role tokens in place (service session unchanged).

        Locking: ``_session_lock`` serializes refresh vs client open; ``credentials._refresh_lock``
        (asyncio.Lock) serializes concurrent STS refreshes. Different locks, same order
        (_session_lock outermost in callers) — no deadlock.
        """
        credentials = self.assumed_role_credentials
        if credentials is None:
            return
        if force:
            async with credentials._refresh_lock:
                await credentials._protected_refresh(is_mandatory=True)
        else:
            await credentials.get_frozen_credentials()
        logger.debug("Refreshed async AWS assumed-role credentials")

    async def litellm_credentials(self) -> dict:
        """Credentials for calls made outside this client (LiteLLM's Bedrock calls).

        - The app role was assumed: its temporary credentials (refreshed when due), so Bedrock runs as the
          same identity as S3, Textract and SES.
        - Access keys, but the role could not be assumed: the keys themselves.
        - No stored keys: empty, so the default credential chain (instance role) is used.
        """
        if self.assumed_role_credentials is not None:
            # Refreshes when due, under the credentials' own refresh lock.
            frozen = await self.assumed_role_credentials.get_frozen_credentials()
            return {
                "aws_access_key_id": frozen.access_key,
                "aws_secret_access_key": frozen.secret_key,
                "aws_session_token": frozen.token,
            }
        if self.aws_access_key_id and self.aws_secret_access_key:
            return {
                "aws_access_key_id": self.aws_access_key_id,
                "aws_secret_access_key": self.aws_secret_access_key,
            }
        return {}

    async def refresh_credentials(self) -> None:
        """Refresh Track B credentials before opening AWS service clients."""
        if self.assumed_role_credentials is None:
            return
        async with self._session_lock:
            await self._refresh_assumed_role_credentials()

    _REFRESHABLE_AUTH_ERROR_CODES = frozenset({
        "ExpiredToken",
        "ExpiredTokenException",
        "InvalidToken",
        "TokenRefreshRequired",
        "InvalidSignatureException",
        "RequestExpired",
    })

    @classmethod
    def is_refreshable_auth_error(cls, exc: BaseException) -> bool:
        """True when refreshing assumed-role credentials and retrying may succeed."""
        if isinstance(exc, ClientError):
            code = exc.response.get("Error", {}).get("Code", "")
            if code in cls._REFRESHABLE_AUTH_ERROR_CODES:
                return True
        msg = str(exc)
        return any(
            marker in msg
            for marker in (
                "ExpiredToken",
                "InvalidSignatureException",
                "Signature expired",
                "security token included in the request is expired",
                "TokenRefreshRequired",
            )
        )

    async def _open_client(self, session, service_name: str, config: Config):
        """Open a service client; refresh credentials once if ``__aenter__`` fails on auth."""
        cm = session.client(service_name, config=config)
        try:
            client = await cm.__aenter__()
            return cm, client
        except Exception as e:
            if self.assumed_role_credentials and self.is_refreshable_auth_error(e):
                logger.warning(
                    "AWS credentials expired during client open, refreshing and retrying"
                )
                async with self._session_lock:
                    await self._refresh_assumed_role_credentials(force=True)
                    session = self.session
                cm = session.client(service_name, config=config)
                client = await cm.__aenter__()
                return cm, client
            raise

    @asynccontextmanager
    async def client(self, service_name: str):
        """Create an async client (single yield; signature retry only on client open)."""
        config = Config(
            connect_timeout=10,
            read_timeout=120,
            retries={"max_attempts": 2},
        )

        async with self._session_lock:
            session = self.session
        cm, aws_client = await self._open_client(session, service_name, config)
        try:
            yield aws_client
        except BaseException as e:
            await cm.__aexit__(type(e), e, e.__traceback__)
            raise
        else:
            await cm.__aexit__(None, None, None)

async def _aws_config_fingerprint(analytiq_client) -> tuple:
    """What identifies the stored AWS configuration: ciphertexts, bucket and save time.

    Reads ``cloud_config`` (type aws), else the legacy ``aws_config``; no decryption.
    """
    db = analytiq_client.mongodb_async[analytiq_client.env]
    projection = {"access_key_id": 1, "secret_access_key": 1, "s3_bucket_name": 1, "created_at": 1, "updated_at": 1}
    doc = await db.cloud_config.find_one({"type": "aws"}, projection)
    if not doc:
        doc = await db.aws_config.find_one({}, projection)
    if not doc:
        return ()
    return tuple(doc.get(k) for k in ("access_key_id", "secret_access_key", "s3_bucket_name", "created_at", "updated_at"))


async def get_aws_client_async(analytiq_client, region_name: str = "us-east-1") -> AsyncAWSClient:
    """
    Get a shared AsyncAWSClient for this process (keyed by env and region).

    The stored AWS configuration is re-checked at most every ``AWS_CONFIG_RECHECK_SECS``; when it
    changed, a new client is built (callers holding the old one finish with it).

    Args:
        analytiq_client: The AnalytiqClient.
        region_name: AWS region name.

    Returns:
        The AsyncAWSClient.
    """
    key = (analytiq_client.env, region_name)
    cached = _async_aws_clients.get(key)
    if cached is not None and time.monotonic() - _async_aws_client_checked_at.get(key, 0.0) < AWS_CONFIG_RECHECK_SECS:
        return cached

    if key not in _async_aws_client_init_locks:
        _async_aws_client_init_locks[key] = asyncio.Lock()

    async with _async_aws_client_init_locks[key]:
        cached = _async_aws_clients.get(key)
        now = time.monotonic()
        if cached is not None and now - _async_aws_client_checked_at.get(key, 0.0) < AWS_CONFIG_RECHECK_SECS:
            return cached

        try:
            fingerprint = await _aws_config_fingerprint(analytiq_client)
        except Exception as e:
            if cached is not None:
                logger.warning(f"Could not re-check the AWS configuration, keeping the current client: {e}")
                _async_aws_client_checked_at[key] = now
                return cached
            fingerprint = None  # build anyway; init() reads the configuration itself

        if cached is not None and fingerprint == _async_aws_client_fingerprints.get(key):
            _async_aws_client_checked_at[key] = now
            return cached
        if cached is not None:
            logger.info(f"AWS configuration changed: rebuilding the AWS client (env={key[0]}, region={key[1]})")

        aws_client = AsyncAWSClient(analytiq_client, region_name)
        await aws_client.init()
        _async_aws_clients[key] = aws_client
        _async_aws_client_fingerprints[key] = fingerprint
        _async_aws_client_checked_at[key] = time.monotonic()
        return aws_client
