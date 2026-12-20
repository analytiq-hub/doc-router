# CLAUDE.md

This file provides guidance to Claude Code (claude.ai/code) when working with code in this repository.

## Development Commands

### Setup and Installation
- Python is managed with **uv**: dependencies are declared in the root `pyproject.toml` and locked in `uv.lock`. `uv run <command>` installs them into **`.venv` at the repository root** before running. There is no makefile.
- `uv run init` - First-time setup: the TypeScript packages and the flows Code node runtime (`--ui` adds the UI tests, `--kind` the kind cluster)
- `uv run dev` - Start all development services: migrations, FastAPI, worker, Vite (`./start-all.sh`)
- `uv run <command> -h` - Each command's options. Commands live in `packages/python/devtasks/` and are listed under `[project.scripts]` in `pyproject.toml`
- `uv add 'pkg>=x'` / `uv add --dev 'pkg>=x'` - Add a dependency; `uv lock --upgrade-package pkg` upgrades one (commit `pyproject.toml` and `uv.lock` together)

### Frontend (Vite SPA)
Navigate to `packages/typescript/frontend/` directory:
- `npm run dev` - Vite dev server on http://localhost:5173
- `npm run build` - Production bundle (`dist-vite/`)
- `npm run preview` - Serve production build locally
- `npm run typecheck` - TypeScript check
- `npm run lint` - ESLint
- `uv run build vite` - Typecheck and build from the repository root

### Backend (FastAPI)
From `packages/python/`:
- `uv run uvicorn app.main:app --reload --host 0.0.0.0 --port 8000` - Start development server
- `uv run python worker/worker.py` - Start background worker process
- `uv run python migrate.py` - Run the database migrations

### Testing
- `uv run tests` - Python tests in parallel, without the slow KB ones; extra arguments go to pytest (`uv run tests -k webhooks`)
- `uv run tests ci|kb|flow|scale|all` - Other Python sets (`ci` is what CI runs)
- `uv run tests ts` / `uv run tests vitest` / `uv run tests ui` - TypeScript SDK and MCP / frontend Vitest / Puppeteer UI tests
- `uv run pytest packages/python/tests/test_x.py` - pytest directly
- Tests are located in `packages/python/tests/` with comprehensive coverage of API endpoints

### Deploy and release
- `uv run deploy compose up [--embedded]` / `down` / `clean` / `logs` - Docker Compose
- `uv run deploy kind setup|up|down|destroy` - Local Kubernetes (kind)
- `uv run build images [frontend|backend] [--push]` - Container images
- `uv run ami build vX.Y.Z` / `uv run aws-marketplace <step> vX.Y.Z` - AWS Marketplace AMI and releases
- `uv run db backup dev` / `uv run db restore dev backups/dev-<time>` - Local database dumps

## Architecture Overview

The Smart Document Router is a full-stack document processing platform with human-in-the-loop workflows for enterprise ERP integration.

### Core Components

**Frontend (Vite + React + TypeScript)**
- Located in `packages/typescript/frontend/src/`
- React Router SPA; routes in `src/router.tsx`, screens in `src/pages/`
- Auth/session via FastAPI cookies (`AppSessionContext`)
- Vite SPA (Next removed); styling is Tailwind 4 + shadcn/Base UI — see `docs/design/ui-migration.md`
- React Flow for visual workflow builder
- Monaco Editor for code editing
- Multi-tenant team structure

**Backend (FastAPI + Python)**
- Main API server in `packages/python/app/`
- FastAPI with Pydantic models for data validation
- MongoDB for data persistence
- Background worker system in `packages/python/worker/`
- Queue-based task processing

**Data Layer (`packages/python/analytiq_data/`)**
- Common utilities and data models
- MongoDB client and operations
- AWS/Textract integration for OCR
- LLM integrations via LiteLLM (OpenAI, Anthropic, Gemini, Groq)
- Document processing pipelines

**SDK (`packages/python/sdk/`)**
- Python client library for API integration
- Type-safe models and API clients
- Examples in `packages/python/sdk/examples/`

### Key Architectural Patterns

**Multi-tenant Team Model**
- Teams contain users, documents, forms, schemas, prompts
- Role-based access control (admin, member)
- Team-scoped data isolation

**Document Processing Pipeline**
- Upload → OCR (Textract) → LLM Processing → Human Review → Export
- Form-based data extraction with JSON Schema validation
- Tag-based categorization and routing

**Authentication & Authorization**
- FastAPI-owned browser session (httpOnly cookie) + OAuth
- Team invitation system

## Development Workflow

### Starting Development Environment
1. Run `uv run init` to install dependencies
2. Configure the top-level `.env` file
3. Start MongoDB locally or use cloud instance
4. Run `uv run dev` or `./start-all.sh` to start all services

### Services Running
- FastAPI backend: http://localhost:8000 (API docs at /docs)
- Vite SPA: http://localhost:5173 — `uv run dev` starts FastAPI + Vite (`DOCROUTER_DEV_VITE=0` to skip UI only). Public env: `VITE_*` (see `src/config/publicEnv.ts`).
- Compose/K8s/release frontend image: **Vite** only (`Dockerfile` targets `frontend` + `runner` nginx, `dist-vite/`)
- Background worker: processes queue tasks
- Static file server: http://localhost:8080 (for public assets)

### Database Setup
- MongoDB database named `test` for development
- Database migrations in `packages/python/analytiq_data/migrations/`
- Backups of the local database (`MONGODB_URI` and `ENV` from `.env`): `uv run db backup dev` writes `backups/dev-<time>/` (git-ignored); `uv run db restore dev backups/dev-<time>` replaces the data (asks first), then runs the migrations. Code: `packages/python/devtasks/db.py`
- MongoDB Compass recommended for database management

### Environment Configuration
- Single `.env` file at project root (MongoDB, AWS, LLM API keys, `PUBLIC_URL`, API URLs)
- Vite reads `VITE_*` from repo root via `vite.config.ts` `loadEnv`
- Log level controlled via `LOG_LEVEL` environment variable

### Code Organization
- Frontend routes: `src/router.tsx`; page components: `src/pages/`
- React components in `src/components/`
- Backend models in `packages/python/app/models.py`
- Shared utilities in `packages/python/analytiq_data/common/`

### Testing Strategy
- Python tests use pytest with async support
- Test database isolation and cleanup
- API endpoint testing with authentication
- Frontend testing not currently configured

### Other
- Use f-strings for python logs

## Flows UI (React Flow editor)

**Reference implementation (read first):** Sibling tree `../n8n` (separate clone). The workflow editor, executions list, and node panels live under `n8n/packages/editor-ui/`, e.g. `src/views/WorkflowExecutionsView.vue`, `src/components/executions/`. Use that tree only to understand behavior and structure before changing DocRouter’s flows UI in `packages/typescript/frontend/src/components/flows/`.

**Naming:** Do not name our functions, files, or identifiers after that product. Prefer neutral terms (`flow`, `executions list`, `node config`, `palette`).

## Repo-specific rules for agents

### `analytiq_data/__init__.py` import behavior
- Do **not** implement lazy module loading (no `__getattr__`, import shims, or conditional imports) in `packages/python/analytiq_data/__init__.py`.
- Keep it as a straightforward eager import file consistent with production packaging expectations.