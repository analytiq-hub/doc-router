# Environment Variables Documentation

This document explains all environment variables used in the DocRouter project, their purpose, and how they are used throughout the codebase.

## Overview

The DocRouter project uses a single `.env` file at the project root that is shared between the FastAPI backend, Vite SPA frontend build, and worker processes. Python loads variables with `python-dotenv`; Vite reads the same file from the repo root (`vite.config.ts` `envDir` and `define` for `VITE_*`).

## Core Application Variables

### `ENV`
- **Purpose**: Defines the current environment (development, production, testing)
- **Default**: `"dev"`
- **Usage**: 
  - Used to determine the MongoDB database name
  - Controls logging and debugging behavior
  - Used in FastAPI backend (`packages/python/app/main.py`, `packages/python/app/auth.py`)
  - Used in worker processes (`packages/python/worker/worker.py`)
  - Used in frontend MongoDB connection (`packages/typescript/frontend/src/utils/mongodb.ts`)
- **Values**: `"dev"`, `"prod"`, `"test"` (for testing)

### `MONGODB_URI`
- **Purpose**: MongoDB connection string
- **Default**: `"mongodb://localhost:27017"`
- **Usage**:
  - Primary database connection for all components
  - Used in FastAPI backend (`packages/python/app/main.py`, `packages/python/app/auth.py`)
  - Used in worker processes (`packages/python/worker/worker.py`)
  - Used in frontend MongoDB connection (`packages/typescript/frontend/src/utils/mongodb.ts`)
  - Used in payments module (`packages/python/app/payments.py`)
- **Format**: `mongodb://[username:password@]host:port[/database]?authSource=admin`

### `MONGODB_ROOT_PASSWORD`, `MONGODB_APP_PASSWORD`, `MONGOT_PASSWORD`
- **Purpose**: Passwords for the bundled MongoDB in `deploy/compose/docker-compose.embedded.yml`
  (MongoDB Community Server + Community Search, access control on): the `root` admin user, the
  `docrouter` user the app connects as, and the `mongot` search sync user.
- **Required**: only for the embedded compose; compose refuses to start without them. Generate them
  with `deploy/compose/mongodb/generate-env.sh <env file>` (`uv run deploy compose up --embedded` does this
  in `.env.compose.embedded`). Alphanumeric, so they need no URL-encoding in `MONGODB_URI`.
- **Changing them**: a new `MONGODB_APP_PASSWORD` or `MONGOT_PASSWORD` takes effect on the next
  `up` (`mongodb-init` updates the users). `MONGODB_ROOT_PASSWORD` is fixed at first start; change it
  with `mongosh` first, then in the env file.
- The embedded compose builds `MONGODB_URI` itself:
  `mongodb://docrouter:${MONGODB_APP_PASSWORD}@mongodb:27017/?replicaSet=rs0&authSource=admin`.
  From the host (Compass, `mongodump`): `mongodb://root:<MONGODB_ROOT_PASSWORD>@127.0.0.1:27018/?directConnection=true&authSource=admin`.

### `MONGODB_MAX_POOL_SIZE`
- **Purpose**: Optional cap on connections in the Motor client pool for the Python backend and workers (one shared pool per process).
- **Default**: `200` when unset.
- **Usage**: Set in production when the cluster connection limit must be shared across many app/worker processes. Parsed in `packages/python/analytiq_data/mongodb/client.py`.

### `MONGODB_MIN_POOL_SIZE`
- **Purpose**: Optional minimum connections kept in the shared Motor pool.
- **Default**: `20` when unset.
- **Usage**: Same module as `MONGODB_MAX_POOL_SIZE`.

### `MONGODB_MAX_IDLE_TIME_MS`
- **Purpose**: Optional idle timeout (ms) after which pooled connections may be closed.
- **Default**: Driver default when unset.
- **Usage**: Same module as `MONGODB_MAX_POOL_SIZE`.

### `FASTAPI_ROOT_PATH`
- **Purpose**: Root path for FastAPI application (useful for reverse proxies)
- **Default**: `"/"`
- **Usage**: Used in FastAPI app configuration (`packages/python/app/main.py`)

## Authentication & browser app URL

### `PUBLIC_URL`
- **Purpose**: Public URL of the Vite SPA as seen by browsers (OAuth `return_to`, login links, CORS).
- **Renamed** from `NEXTAUTH_URL` (a name left over from NextAuth.js). Setting only `NEXTAUTH_URL` is an
  error: the API server and worker refuse to start and print the `PUBLIC_URL=…` line to use instead.
- **Required in production.** Without it, `ENV` `dev`, `test` and `pytest*` default to
  `http://localhost:5173`; any other `ENV` refuses to start.
- **Usage**:
  - Used in FastAPI backend for CORS configuration
  - Used in payments module for webhook URLs
  - Added to CORS allowed origins if present
  - Allowed `Origin` for cookie-authenticated changes (CSRF check, `app/auth.py::check_csrf`)
  - Decides the session cookie's `Secure` flag: set when this URL starts with `https://`
- **Format**: `https://yourdomain.com`, `http://localhost:3000` (compose edge), or `http://localhost:5173` (pure Vite dev)
- **Vite dev note**: Register OAuth redirect URIs for **5173** even when this variable points at **3000**; the SPA passes `app_origin` on OAuth start (see `vite_smoke_test_5173.md`).

### `APP_SECRET`
- **Purpose**: Shared symmetric key for browser session JWTs (HS256) and default at-rest encryption of stored credentials/API tokens
- **Required**: Yes (same value on FastAPI backend and workers)
- **Usage**:
  - Session JWT mint/verify (`packages/python/app/session_jwt.py`, `packages/python/app/auth.py`)
  - Token encryption/decryption (`packages/python/analytiq_data/crypto/encryption.py`)
- **Local dev / compose deploy**: `scripts/check-app-secret-env.sh` runs from `start-all.sh` and `uv run deploy compose up` if `.env` still defines `NEXTAUTH_SECRET` or omits `APP_SECRET`.

### `ADMIN_PASSWORD_CHANGE_REQUIRED`
- **Purpose**: The admin created at first start from `ADMIN_EMAIL` / `ADMIN_PASSWORD` must set a new
  password at first sign-in (the UI shows a change-password page on every route until then).
  Replacing that bootstrap password also deletes the account's API tokens.
- **Default**: off. Set to `true` when `ADMIN_PASSWORD` is known outside the app (the AWS
  Marketplace AMI uses the EC2 instance ID).
- **Notes**: Applies only when the admin user is created; existing users are never changed.

### `SESSION_TTL_HOURS`
- **Purpose**: Lifetime of a browser session (session JWT `exp` and cookie `Max-Age`), in hours
- **Default**: `168` (7 days)
- **Notes**: A password change ends every session issued before it. Session cookies from before
  sessions expired (no `exp`) are accepted until a cutoff recorded on the first start of that
  release (first start + this TTL) and are replaced by an expiring cookie on use.

### `LOGIN_MAX_FAILURES_PER_EMAIL`, `LOGIN_MAX_FAILURES_PER_IP`, `LOGIN_THROTTLE_WINDOW_MINUTES`
- **Purpose**: Password sign-in throttling (`packages/python/app/login_throttle.py`)
- **Defaults**: `5` failures per email, `20` per client IP, within `15` minutes; over the limit,
  sign-in answers `429` with `Retry-After`
- **Client IP**: `X-Real-IP` as set by the bundled nginx, else the socket peer

### `OUTBOUND_ALLOW_HOSTS`
- **Purpose**: Internal targets that webhooks, the flows HTTP Request node and flow credential
  requests may call. By default only public addresses are allowed (no loopback, private,
  link-local/metadata, carrier-grade NAT, reserved ranges); see `packages/python/analytiq_data/net_guard.py`
- **Format**: comma-separated host names, IP addresses and CIDR ranges, e.g.
  `erp.corp.local,10.20.0.0/16`
- **Default**: empty (the AWS Marketplace AMI ships with it empty)

### `FLOW_WEBHOOK_TRUST_X_FORWARDED_FOR`
- **Purpose**: How many reverse proxies in front of the app append to `X-Forwarded-For`, for a
  flow webhook's IP whitelist (`packages/python/analytiq_data/flows/webhook_params.py`)
- **Values**: a number of proxies (`1`, `2`, …), or `true` / `yes` / `on` for one. With `N`, the
  whitelist checks the `N`-th entry from the right (the address the outermost trusted proxy saw);
  entries left of it were written by the client and are never trusted. With fewer entries than
  `N`, or unset, the TCP peer is checked
- **Default**: unset. Set it only when every request passes those proxies

### `FLOW_WEBHOOK_SYNC_MAX_CONCURRENT`
- **Purpose**: Flow webhooks that reply with the run's output (`last_node`,
  `respond_to_webhook`) run in the API process; at most this many at once per process, more get
  `429` with `Retry-After` before anything is stored
- **Default**: `8`

### `AUTH_GITHUB_ID`
- **Purpose**: GitHub OAuth application client ID
- **Usage**: FastAPI Google/GitHub login (`packages/python/app/routes/account_auth.py`)

### `AUTH_GITHUB_SECRET`
- **Purpose**: GitHub OAuth application client secret
- **Usage**: FastAPI Google/GitHub login (`packages/python/app/routes/account_auth.py`)

### `AUTH_GOOGLE_ID`
- **Purpose**: Google OAuth application client ID
- **Usage**: FastAPI Google/GitHub login (`packages/python/app/routes/account_auth.py`)

### `AUTH_GOOGLE_SECRET`
- **Purpose**: Google OAuth application client secret
- **Usage**: FastAPI Google/GitHub login (`packages/python/app/routes/account_auth.py`)

## Frontend configuration (Vite)

### `VITE_FASTAPI_FRONTEND_URL`
- **Purpose**: API path or URL baked into the SPA for browser requests (`publicEnv.ts`, `packages/typescript/frontend/src/utils/api.ts`)
- **Default**: `/fastapi` (same-origin via dev proxy or compose nginx)
- **Host dev**: usually `/fastapi` with Vite proxy to `VITE_BACKEND_URL` / `http://127.0.0.1:8000`
- **Docker production build**: often `/fastapi` when the edge nginx forwards `/fastapi` to FastAPI

### `VITE_APP_NAME` / `VITE_APP_FAVICON`
- **Purpose**: Product name and favicon path in the UI (`src/config/branding.ts`)
- **Aliases at build time**: `APP_NAME` → `VITE_APP_NAME`, `APP_FAVICON` → `VITE_APP_FAVICON` (`vite.config.ts`)

### `PUBLIC_API_URL`
- **Purpose**: Operator-facing URL for the FastAPI **runtime** (OAuth redirect URIs, flow credentials) and optional alias for `VITE_FASTAPI_FRONTEND_URL` at Vite build time
- **Default**: `"http://localhost:8000"` (host dev); `/fastapi` or `https://<domain>/fastapi` in Docker/production
- **Usage**:
  - Flow OAuth redirect URIs (`packages/python/analytiq_data/flows/credential_runtime.py`)
  - Backend/worker must receive a **full absolute URL** in production (not only a path prefix)

### `VITE_BACKEND_URL`
- **Purpose**: Vite dev-server proxy target for `/fastapi` (defaults to `http://127.0.0.1:8000` in `vite.config.ts`)

## AWS Configuration

### `AWS_ACCESS_KEY_ID`
- **Purpose**: AWS access key for AWS services
- **Usage**:
  - AWS client initialization (`packages/python/analytiq_data/aws/client.py`)
  - Used in startup process (`packages/python/app/startup.py`)

### `AWS_SECRET_ACCESS_KEY`
- **Purpose**: AWS secret access key for AWS services
- **Usage**:
  - AWS client initialization (`packages/python/analytiq_data/aws/client.py`)
  - Used in startup process (`packages/python/app/startup.py`)

### `AWS_S3_BUCKET_NAME`
- **Purpose**: The install's S3 bucket: the blob store keeps document files, OCR output and flow
  files in it (under `<ENV>/teams/<team_id>/…`). Textract reads stored PDFs there in place, and
  scratch copies of others (a local disk's, a flow item's) under `textract/tmp/`. Without a bucket,
  Textract is not offered.
  See [blob_storage_backend_plan.md](blob_storage_backend_plan.md)
- **Default**: none. The app refuses to start without a blob store: set this, or `BLOB_BACKEND=local`
  and `LOCAL_BLOB_ROOT`
- **Not editable in System > AWS** (it was until 2026-12-23): changing it would hide every stored
  document. System > AWS shows it

### `BLOB_BACKEND`
- **Purpose**: Where document files, OCR output and flow files are kept: `s3` (the bucket above) or
  `local` (a folder, `LOCAL_BLOB_ROOT`)
- **Default**: `s3` when `AWS_S3_BUCKET_NAME` is set; otherwise none, and the app refuses to start
- **Code**: `packages/python/analytiq_data/blobstore/`

### `LOCAL_BLOB_ROOT`
- **Purpose**: With `BLOB_BACKEND=local`, the folder files are kept in (`<root>/<ENV>/teams/…`).
  Every process that reads or writes files (the backend, the workers) must see the same folder: one
  host's disk, an NFS or SMB share, or a Kubernetes `ReadWriteMany` volume
- **Checked at startup**: the app writes, reads and deletes a test file there, and refuses to start
  if it cannot
- **Docker Compose**: the folder is `/data/blobs` in the containers, the `doc-router-blobs` volume or
  the host folder `LOCAL_BLOB_PATH`. **Helm**: `storage.backend: local` (see `deploy/README.md`)

### `AWS_S3_SSE`, `AWS_S3_SSE_KMS_KEY_ID`
- **Purpose**: Encryption of every S3 write (blob store files and Textract scratch copies), e.g.
  `aws:kms` with a KMS key id. Empty: the bucket's default encryption

### `AWS_BEDROCK_API_KEY`
- **Purpose**: AWS Bedrock API key for LLM services
- **Usage**: LLM provider configuration (`packages/python/analytiq_data/llm/providers.py`)

## Email Configuration

Email is optional (`packages/python/app/email_transport.py`). The transport is resolved at send time:
`EMAIL_TRANSPORT` if set; otherwise SMTP settings (saved under Settings → Email, or seeded from the
`SMTP_*` variables); otherwise Amazon SES when `SES_FROM_EMAIL` is set; otherwise **none**. With no
email, self-registration is off, invitations return a link to share, and verification emails are not
sent; admins create users or invite them by link.

### `SES_FROM_EMAIL`
- **Purpose**: Sender address for Amazon SES. Setting it selects SES (unless SMTP is configured or
  `EMAIL_TRANSPORT` says otherwise). Uses the AWS credentials from Settings → AWS or the default
  credential chain.

### `EMAIL_TRANSPORT`
- **Purpose**: Hard override of the transport: `ses`, `smtp` or `none`. Unset (default) chooses
  automatically as described above. Settings → Email shows when it is set.

### `SMTP_HOST`, `SMTP_PORT`, `SMTP_USER`, `SMTP_PASSWORD`, `SMTP_FROM`, `SMTP_SECURITY`
- **Purpose**: SMTP server (Microsoft 365, Google Workspace, SendGrid, Mailgun, a company relay, or
  Amazon SES SMTP credentials).
- **Defaults**: `SMTP_PORT=587`, `SMTP_SECURITY=starttls` (`ssl` for port 465, `none` for an
  unencrypted relay). EC2 blocks outbound port 25 by default.
- **Precedence**: these only **seed** the stored settings when none exist yet; once saved (by the
  seed or in Settings → Email), the stored settings win and later changes to these variables are
  ignored. The password is stored encrypted with `APP_SECRET`.

## LLM Provider API Keys

The following environment variables are used for various LLM providers:

### `ANTHROPIC_API_KEY`
- **Purpose**: Anthropic API key for Claude models
- **Usage**: LLM provider configuration (`packages/python/analytiq_data/llm/providers.py`)

### `AZURE_OPENAI_API_KEY`
- **Purpose**: Azure OpenAI API key
- **Usage**: LLM provider configuration (`packages/python/analytiq_data/llm/providers.py`)

### `AZURE_AI_STUDIO_API_KEY`
- **Purpose**: Azure AI Studio API key
- **Usage**: LLM provider configuration (`packages/python/analytiq_data/llm/providers.py`)

### `AZURE_TENANT_ID`, `AZURE_CLIENT_ID`, `AZURE_CLIENT_SECRET`, `AZURE_API_BASE`
- **Purpose**: Microsoft Entra service principal credentials and Foundry endpoint base URL for the `azure_ai` (Microsoft Foundry) LLM provider.
- **`AZURE_API_BASE`**: HTTPS URL used as LiteLLM `api_base` (for example `https://<resource>.services.ai.azure.com`). Can be set here or persisted via **Account → Development → Azure setup** (`packages/python/analytiq_data/cloud/cloud_config.py`, `packages/python/app/routes/azure.py`, startup seed in `packages/python/app/startup.py`).

### `GEMINI_API_KEY`
- **Purpose**: Google Gemini API key
- **Usage**: LLM provider configuration (`packages/python/analytiq_data/llm/providers.py`)

### `GROQ_API_KEY`
- **Purpose**: Groq API key
- **Usage**: LLM provider configuration (`packages/python/analytiq_data/llm/providers.py`)

### `MISTRAL_API_KEY`
- **Purpose**: Mistral AI API key
- **Usage**: LLM provider configuration (`packages/python/analytiq_data/llm/providers.py`)

### `OPENAI_API_KEY`
- **Purpose**: OpenAI API key
- **Usage**: LLM provider configuration (`packages/python/analytiq_data/llm/providers.py`)

### `VERTEX_AI_API_KEY`
- **Purpose**: Google Vertex AI API key
- **Usage**: LLM provider configuration (`packages/python/analytiq_data/llm/providers.py`)

## Payment Configuration (Stripe)

### `STRIPE_SECRET_KEY`
- **Purpose**: Stripe secret key for payment processing
- **Usage**: Stripe client initialization (`packages/python/app/payments.py`)

### `STRIPE_WEBHOOK_SECRET`
- **Purpose**: Stripe webhook secret for verifying webhook signatures
- **Usage**: Stripe webhook verification (`packages/python/app/payments.py`)

## System Administration

### `ADMIN_EMAIL`
- **Purpose**: Email address for the default system administrator
- **Usage**: System initialization (`packages/python/app/startup.py`)

### `ADMIN_PASSWORD`
- **Purpose**: Password for the default system administrator
- **Usage**: System initialization (`packages/python/app/startup.py`)

## Product license

### `LICENSE_PUBLIC_KEY_PATH`
- **Purpose**: Override path to the Ed25519 public key PEM used to verify `DRLIC1` license tokens
- **Default**: packaged key at `analytiq_data/licensing/keys/license-public.pem`
- **Usage**: Tests and alternate key material (`packages/python/analytiq_data/licensing/`)

### `LICENSE_KEY`
- **Purpose**: Bootstrap raw license token into Mongo if no `license_key` is stored yet
- **Default**: unset
- **Usage**: On-prem install / first API start (`ad.licensing.bootstrap_license_if_needed`)

### `LICENSE_FILE`
- **Purpose**: Same as `LICENSE_KEY`, but read the token from a file path
- **Default**: unset

### `LICENSE_CHECK_INTERVAL_SECONDS`
- **Purpose**: How often the API process re-verifies the stored license and updates `state`
- **Default**: `300`
- **Usage**: Background license checker in FastAPI lifespan

### `INSTALLATION_ID`
- **Purpose**: Seed the stable deployment installation id once (otherwise a UUID is generated)
- **Default**: unset
- **Usage**: License bind claim `deployment.installation_id`

## Worker Configuration

### `DOCROUTER_WORKERS_ENABLED`
- **Purpose**: Whether the FastAPI process starts asyncio queue consumers (OCR, LLM, KB index, webhook, flow_run). Set to `0` or `false` on the API when queue work runs only in `worker/worker.py` (for example Docker Compose `queue-worker`). Unset defaults to enabled for local combined dev (`uv run deploy`).
- **Default**: enabled when unset
- **Usage**: `packages/python/app/main.py` lifespan. Does not affect stored worker counts in `system_settings` (see Worker settings in the admin UI).

### `N_UVICORN_WORKERS`
- **Purpose**: Number of Uvicorn OS worker processes (`uvicorn ... --workers`). Each process loads the FastAPI app independently; when `DOCROUTER_WORKERS_ENABLED` is on, queue parallelism multiplies by this count. Not used with `uvicorn --reload` (single process).
- **Default**: `"1"`
- **Usage**: Docker Compose and Helm backend command line; set in environment so the shell can expand it in the start command.

## Logging Configuration

### `LOG_LEVEL`
- **Purpose**: Logging level for the application
- **Default**: `"INFO"`
- **Usage**: Logging configuration (`packages/python/analytiq_data/common/setup.py`)
- **Values**: `DEBUG`, `INFO`, `WARNING`, `ERROR`, `CRITICAL`

## CORS Configuration

### `CORS_ORIGINS`
- **Purpose**: Comma-separated list of allowed CORS origins
- **Default**: `"http://localhost:3000,http://127.0.0.1:3000,http://host.docker.internal:3000"`
- **Usage**: CORS middleware configuration (`packages/python/app/main.py`)

## Testing Variables

### `BASE_URL`
- **Purpose**: Base URL for UI testing
- **Default**: `"http://localhost:5173"` (`uv run dev` Vite); use `http://localhost:3000` for compose edge
- **Usage**: UI test configuration (`tests-ui/utils/test-helpers.ts`)

### `API_URL`
- **Purpose**: API URL for UI testing
- **Default**: `"http://localhost:8000"`
- **Usage**: UI test configuration (`tests-ui/utils/test-helpers.ts`)

### `SCREENSHOTS`
- **Purpose**: Enable screenshot capture during tests
- **Usage**: UI test configuration (`tests-ui/utils/test-helpers.ts`)

### `HEADLESS`
- **Purpose**: Run browser tests in headless mode
- **Default**: `true`
- **Usage**: UI test configuration (`tests-ui/setup.ts`)

### `SLOW_MO`
- **Purpose**: Slow down test execution for debugging
- **Usage**: UI test configuration (`tests-ui/setup.ts`)

### `DEVTOOLS`
- **Purpose**: Enable browser devtools during tests
- **Usage**: UI test configuration (`tests-ui/setup.ts`)

## MCP (Model Context Protocol) Variables

### `DOCROUTER_URL`
- **Purpose**: DocRouter API URL for MCP server
- **Usage**: MCP server configuration (`packages/docrouter_mcp/docrouter_mcp_server.py`)

### `DOCROUTER_TEAM_ID`
- **Purpose**: Team ID for MCP server
- **Usage**: MCP server configuration (`packages/docrouter_mcp/docrouter_mcp_server.py`)

### `DOCROUTER_TEAM_API_TOKEN`
- **Purpose**: Team API token for MCP server
- **Usage**: MCP server configuration (`packages/docrouter_mcp/docrouter_mcp_server.py`)

## Database Configuration

### `MONGO_URI`
- **Purpose**: Alternative MongoDB URI (used in payments module)
- **Default**: `"mongodb://localhost:27017"`
- **Usage**: Payments module database connection (`packages/python/app/payments.py`)

## Environment-Specific Behavior

### Development Environment (`ENV=dev`)
- Uses local MongoDB instance
- Enables detailed logging
- Allows localhost CORS origins
- Uses development API keys

### Production Environment (`ENV=prod`)
- Uses production MongoDB instance
- Restricts CORS origins
- Uses production API keys
- Enables security features

### Testing Environment (`ENV=pytest`)
- Uses test-specific database
- Enables test-specific configurations
- Used for automated testing

## Docker vs Host-Side Development Configuration

The following variables need to be configured differently when running in Docker containers versus host-side development:

### `MONGODB_URI`
- **Host-side Development**: 
  - Default: `mongodb://localhost:27017`
  - Points to local MongoDB instance running on the host
- **Docker Setup**:
  - **With embedded MongoDB**: `mongodb://admin:admin@mongodb:27017?authSource=admin`
  - **With external MongoDB**: `mongodb://YOUR_HOST_IP:27017` (replace YOUR_HOST_IP with actual host IP)
  - Uses Docker service names (`mongodb`) instead of `localhost`

### `PUBLIC_API_URL`
- **Host-side Development**: 
  - Default: `http://localhost:8000`
  - Frontend connects to backend on localhost
- **Docker Setup**:
  - Frontend build: `/fastapi` (same-origin relative path via nginx) or `https://<domain>/fastapi`
  - Backend/worker runtime: full absolute URL, e.g. `https://<domain>/fastapi` (required for OAuth redirect URIs)

### `FASTAPI_ROOT_PATH`
- **Host-side Development**: 
  - Default: `/`
  - No path prefix needed
- **Docker Setup**:
  - Default: `/fastapi`
  - Often set to `/fastapi` for reverse proxy configurations

### `PUBLIC_URL`
- **Host-side Development**: 
  - Default: `http://localhost:5173` (only for `ENV` dev / test / pytest*)
- **Docker Setup**:
  - Should match the external URL where the frontend is accessible
  - May need to be set to the host's public IP or domain

### `CORS_ORIGINS`
- **Host-side Development**: 
  - Default: `http://localhost:3000,http://127.0.0.1:3000,http://host.docker.internal:3000`
- **Docker Setup**:
  - May need to include additional origins for container-to-container communication
  - Should include the external frontend URL

### Network-Specific Variables

#### Docker Container Communication
When running in Docker, containers communicate using service names:
- `mongodb://mongodb:27017` (instead of `mongodb://localhost:27017`)
- `http://backend:8000` (for internal container-to-container communication)

#### Host Gateway Access
Docker containers can access host services using:
- `host.docker.internal` (on Docker Desktop)
- Host machine IP address (on Linux)

### Example Configurations

#### Host-Side Development (.env)
```bash
ENV=dev
MONGODB_URI=mongodb://localhost:27017
PUBLIC_API_URL=http://localhost:8000
FASTAPI_ROOT_PATH=/
PUBLIC_URL=http://localhost:3000
CORS_ORIGINS=http://localhost:3000,http://127.0.0.1:3000
```

#### Docker with Embedded MongoDB (.env)
```bash
ENV=dev
MONGODB_URI=mongodb://admin:admin@mongodb:27017?authSource=admin
PUBLIC_API_URL=http://localhost:8000
FASTAPI_ROOT_PATH=/fastapi
PUBLIC_URL=http://localhost:3000
CORS_ORIGINS=http://localhost:3000,http://127.0.0.1:3000,http://host.docker.internal:3000
```

#### Docker with External MongoDB (.env)
```bash
ENV=dev
MONGODB_URI=mongodb://YOUR_HOST_IP:27017
PUBLIC_API_URL=http://localhost:8000
FASTAPI_ROOT_PATH=/fastapi
PUBLIC_URL=http://localhost:3000
CORS_ORIGINS=http://localhost:3000,http://127.0.0.1:3000,http://host.docker.internal:3000
```

### Key Differences Summary

| Variable | Host Development | Docker Setup |
|----------|------------------|--------------|
| `MONGODB_URI` | `localhost:27017` | `mongodb:27017` or `YOUR_HOST_IP:27017` |
| `FASTAPI_ROOT_PATH` | `/` | `/fastapi` |
| Container Communication | N/A | Uses service names |
| Network Access | Direct localhost | Via Docker network |
| CORS Origins | Localhost only | May include additional origins |

## File Loading

The environment variables are loaded from the top-level `.env` file using:
- Python: `python-dotenv` in `packages/python/analytiq_data/common/setup.py`
- Vite: `loadEnv` + `define` in `packages/typescript/frontend/vite.config.ts` (`envDir` = repo root)

## Example .env File Structure

```bash
# Core Application
ENV=dev
MONGODB_URI=mongodb://localhost:27017
FASTAPI_ROOT_PATH=/

# Authentication
PUBLIC_URL=http://localhost:3000
APP_SECRET=your-app-secret-here
AUTH_GITHUB_ID=your-github-client-id
AUTH_GITHUB_SECRET=your-github-client-secret
AUTH_GOOGLE_ID=your-google-client-id
AUTH_GOOGLE_SECRET=your-google-client-secret

# Frontend
PUBLIC_API_URL=http://localhost:8000

# AWS Configuration
AWS_ACCESS_KEY_ID=your-aws-access-key
AWS_SECRET_ACCESS_KEY=your-aws-secret-key
AWS_S3_BUCKET_NAME=analytiq-data

# LLM Providers
ANTHROPIC_API_KEY=your-anthropic-key
OPENAI_API_KEY=your-openai-key
GEMINI_API_KEY=your-gemini-key
GROQ_API_KEY=your-groq-key

# Email
SES_FROM_EMAIL=noreply@yourdomain.com

# Payments
STRIPE_SECRET_KEY=your-stripe-secret-key
STRIPE_WEBHOOK_SECRET=your-stripe-webhook-secret

# System Admin
ADMIN_EMAIL=admin@yourdomain.com
ADMIN_PASSWORD=secure-admin-password

# Workers
DOCROUTER_WORKERS_ENABLED=1
N_UVICORN_WORKERS=1

# Logging
LOG_LEVEL=INFO

# CORS
CORS_ORIGINS=http://localhost:3000,http://127.0.0.1:3000
```
