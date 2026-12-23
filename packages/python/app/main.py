# main.py

# Standard library imports
import os
import sys
import asyncio
import logging
import warnings
from contextlib import asynccontextmanager
# Defer litellm import to avoid event loop warnings
# import litellm

# Suppress Pydantic deprecation warnings
warnings.filterwarnings("ignore", category=DeprecationWarning, module="pydantic")

# Set up the path first, before other imports
cwd = os.path.dirname(os.path.abspath(__file__))
sys.path.append(f"{cwd}/..")

# Third-party imports
from bson.errors import InvalidId
from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse
from fastapi.security import HTTPBearer
from fastapi.middleware.cors import CORSMiddleware

# Local imports
from app import startup
from app.deployment import ensure_team_types
from app.session_jwt import SESSION_COOKIE_NAME, ensure_legacy_sessions_cutoff, set_session_cookie
from app.routes.payments import payments_router, init_payments
from app.routes.documents import documents_router
from app.routes.cases import cases_router
from app.routes.ocr import ocr_router
from app.routes.llm import llm_router
from app.routes.prompts import prompts_router
from app.routes.schemas import schemas_router
from app.routes.tags import tags_router
from app.routes.forms import forms_router
from app.routes.aws import aws_router
from app.routes.gcp import gcp_router
from app.routes.azure import azure_router
from app.routes.system_settings import system_settings_router
from app.routes.token import token_router
from app.routes.account_auth import account_auth_router
from app.routes.feedback import feedback_router
from app.routes.teams import teams_router
from app.routes.team_permissions import team_permissions_router
from app.routes.users import users_router
from app.routes.emails import emails_router
from app.routes.redirect import redirect_router
from app.routes.webhooks import webhooks_router
from app.routes.knowledge import knowledge_router
from app.routes.knowledge_bases import knowledge_bases_router
from app.routes.agent import agent_router
from app.routes.flows import flows_router
from app.routes.flow_chat import chat_router
from app.routes.flows_credentials import flow_credentials_router
from app.routes.license import license_router
from app.licensing_gate import LicenseGateMiddleware
from app.frontend_origins import frontend_origins
import analytiq_data as ad
from analytiq_data.common.branding import app_name

# Set up the environment variables. This reads the .env file.
ad.common.setup()

# Environment variables
ENV = os.getenv("ENV", "dev")
FASTAPI_ROOT_PATH = os.getenv("FASTAPI_ROOT_PATH", "/")
MONGODB_URI = os.getenv("MONGODB_URI")
SES_FROM_EMAIL = os.getenv("SES_FROM_EMAIL")

logger = logging.getLogger(__name__)

logger.info(f"ENV: {ENV}")
logger.info(f"FASTAPI_ROOT_PATH: {FASTAPI_ROOT_PATH}")
logger.info(f"MONGODB_URI: {MONGODB_URI}")
logger.info(f"SES_FROM_EMAIL: {SES_FROM_EMAIL}")
logger.info(f"Blob store: {ad.blobstore.describe_configured_store()}")

# Define MongoDB connection check function to be used in lifespan
async def check_mongodb_connection(uri):
    """Ping MongoDB using the shared Motor client (same pool and options as the app)."""
    try:
        mongo_client = ad.mongodb.get_mongodb_client_async()
        await mongo_client.admin.command("ismaster")
        logger.info(f"MongoDB connection successful at {uri}")
        return True
    except Exception as e:
        logger.error(f"Failed to connect to MongoDB at {uri}: {e}")
        return False

UPLOAD_DIR = "data"


@asynccontextmanager
async def lifespan(app):
    # PUBLIC_URL (formerly NEXTAUTH_URL) must be set in production; refuse to start otherwise.
    ad.common.check_public_url()
    # Check MongoDB connectivity first
    await check_mongodb_connection(MONGODB_URI)

    analytiq_client = ad.common.get_analytiq_client()
    # Documents are kept in the blob store: refuse to start without one (S3 or a local disk), naming
    # the bucket this install used before when it was set in System > AWS.
    await ad.blobstore.require_store_or_explain(ad.common.get_async_db(analytiq_client))
    await ad.blobstore.check_store_at_startup(analytiq_client)
    await startup.setup_admin(analytiq_client)
    # AWS Marketplace mode: every team is enterprise (no credits or plans).
    await ensure_team_types(ad.common.get_async_db(analytiq_client))
    # Re-sync LLM providers/models from source config on every startup so that
    # code changes (new models, renames) propagate to the llm_providers
    # collection. The upsert preserves user-set tokens, enabled models, and
    # chat-agent selections, so it is safe to run unconditionally.
    await ad.llm.providers.setup_llm_providers(analytiq_client)
    await startup.setup_api_creds(analytiq_client)

    # Initialize payments (Stripe sync only; indexes via ensure_runtime_indexes)
    db = ad.common.get_async_db(analytiq_client)
    await init_payments(db)

    await ad.mongodb.ensure_runtime_indexes(db)

    # Sessions from before expiring tokens are accepted until this cutoff (fixed on first start).
    legacy_until = await ensure_legacy_sessions_cutoff(db)
    logger.info(f"Legacy (non-expiring) session cookies accepted until {legacy_until.isoformat()}")

    if os.getenv("FLOW_SCHEDULER_ENABLED", "1") == "1":
        await ad.flows.start_flow_trigger_service(analytiq_client)

    await ad.licensing.start_license_checker()

    # Check AWS setup in the background (logged), when AWS is configured.
    if os.getenv("AWS_SETUP_CHECK_AT_STARTUP", "1") == "1":
        from app.routes.aws import run_startup_setup_check

        aws_check_task = asyncio.create_task(run_startup_setup_check(analytiq_client))
        aws_check_task.add_done_callback(lambda t: t.exception() if not t.cancelled() else None)

    # Recover stale queue messages and orphaned flow runs, then start background workers.
    await ad.system.workers.recover_on_worker_startup(analytiq_client)

    worker_pool = None
    worker_supervisor = None
    if ad.system.workers.docrouter_queue_workers_enabled_in_process():
        worker_pool, worker_supervisor = await ad.system.workers.start_worker_pool()
    else:
        logger.info("DOCROUTER_WORKERS_ENABLED is off; skipping in-process queue workers")

    yield

    if worker_supervisor is not None:
        worker_supervisor.cancel()
    if worker_pool is not None:
        await worker_pool.shutdown()
    if worker_supervisor is not None:
        await asyncio.gather(worker_supervisor, return_exceptions=True)

    await ad.flows.stop_flow_trigger_service()
    await ad.licensing.stop_license_checker()

    await ad.blobstore.close_clients()
    await ad.mongodb.close_shared_async_client()

# Create the FastAPI app with the lifespan
app = FastAPI(
    title=app_name(),
    root_path=FASTAPI_ROOT_PATH,
    lifespan=lifespan
)
security = HTTPBearer()

cors_origins = frontend_origins()
logger.info(f"CORS allowed origins: {cors_origins}")

# An unhandled exception would make uvicorn send a 500 without "Connection: close" and then close
# the socket, so a client reusing that keep-alive connection gets ECONNRESET on its next request.
# Answer such errors here instead (innermost middleware: inside CORS, so the 500 keeps CORS headers).
@app.exception_handler(InvalidId)
async def invalid_object_id(request: Request, exc: InvalidId):
    return JSONResponse(status_code=400, content={"detail": f"Invalid ID: {exc}"})


@app.middleware("http")
async def unhandled_errors_as_500(request: Request, call_next):
    try:
        return await call_next(request)
    except Exception:
        logger.exception(f"Unhandled error in {request.method} {request.url.path}")
        return JSONResponse(status_code=500, content={"detail": "Internal Server Error"})


@app.middleware("http")
async def forwarded_prefix_root_path(request: Request, call_next):
    """Swagger/ReDoc: browser uses /fastapi/docs but must load /fastapi/openapi.json."""
    prefix = (request.headers.get("x-forwarded-prefix") or "").strip().rstrip("/")
    if prefix and (request.scope.get("root_path") or "") in ("", "/"):
        request.scope["root_path"] = prefix
    return await call_next(request)


@app.middleware("http")
async def refresh_session_cookie_middleware(request: Request, call_next):
    """Replace a legacy (never-expiring) session cookie with a fresh one (set by app.auth)."""
    response = await call_next(request)
    token = getattr(request.state, "refreshed_session_token", None)
    if token and not _sets_session_cookie(response):
        # The route's own session cookie wins (e.g. a password change minted one after this
        # refresh token; overwriting it would sign the user out on the next request).
        set_session_cookie(response, request, token)
    return response


def _sets_session_cookie(response) -> bool:
    prefix = f"{SESSION_COOKIE_NAME}="
    return any(h.startswith(prefix) for h in response.headers.getlist("set-cookie"))


# License expiry gate innermost relative to CORS so 403 responses still get CORS headers.
app.add_middleware(LicenseGateMiddleware)

app.add_middleware(
    CORSMiddleware,
    allow_origins=cors_origins,
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
    expose_headers=["Content-Disposition"] # Needed to expose the Content-Disposition header to the frontend
)

app.include_router(redirect_router)
app.include_router(payments_router)
app.include_router(documents_router)
app.include_router(cases_router)
app.include_router(ocr_router)
app.include_router(llm_router)
app.include_router(prompts_router)
app.include_router(schemas_router)
app.include_router(tags_router)
app.include_router(forms_router)
app.include_router(token_router)
app.include_router(aws_router)
app.include_router(gcp_router)
app.include_router(azure_router)
app.include_router(system_settings_router)
app.include_router(license_router)
app.include_router(account_auth_router)
app.include_router(feedback_router)
app.include_router(teams_router)
app.include_router(team_permissions_router)
app.include_router(users_router)
app.include_router(emails_router)
app.include_router(webhooks_router)
app.include_router(knowledge_router)
app.include_router(knowledge_bases_router)
app.include_router(agent_router)
app.include_router(flows_router)
app.include_router(chat_router)
app.include_router(flow_credentials_router)

# DocRouter product nodes at API startup; flow builtins register per revision (Phase D).
ad.flows.register_docrouter_nodes()
