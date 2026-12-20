# CLAUDE.md

This file provides guidance to Claude Code (claude.ai/code) when working with code in this repository.

## Development Commands

### Setup and Installation
- The Python virtual environment is **`.venv` at the repository root**. Activate it from the repo top: `. .venv/bin/activate` (not from `packages/python` alone).
- `make setup` - Set up Python virtual environment and install all dependencies
- `make dev` - Start all development services (equivalent to `./start-all.sh`)
- `make tests` - Run Python tests in packages/python/tests/
- `make clean` - Remove virtual environment

### Frontend (Vite SPA)
Navigate to `packages/typescript/frontend/` directory:
- `npm run dev` - Vite dev server on http://localhost:5173
- `npm run build` - Production bundle (`dist-vite/`)
- `npm run preview` - Serve production build locally
- `npm run typecheck` - TypeScript check
- `npm run lint` - ESLint

### Backend (FastAPI)
From `packages/` directory with activated virtual environment:
- `uvicorn app.main:app --reload --host 0.0.0.0 --port 8000` - Start development server
- `python worker/worker.py` - Start background worker process

### Testing
- `. .venv/bin/activate; pytest -n auto packages/python/tests/` - Run all Python tests with parallel execution
- Tests are located in `packages/python/tests/` with comprehensive coverage of API endpoints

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
- Multi-tenant organization structure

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

**Multi-tenant Organization Model**
- Organizations contain users, documents, forms, schemas, prompts
- Role-based access control (admin, member)
- Organization-scoped data isolation

**Document Processing Pipeline**
- Upload → OCR (Textract) → LLM Processing → Human Review → Export
- Form-based data extraction with JSON Schema validation
- Tag-based categorization and routing

**Authentication & Authorization**
- FastAPI-owned browser session (httpOnly cookie) + OAuth
- Organization invitation system

## Development Workflow

### Starting Development Environment
1. Run `make setup` to install dependencies
2. Configure the top-level `.env` file
3. Start MongoDB locally or use cloud instance
4. Run `make dev` or `./start-all.sh` to start all services

### Services Running
- FastAPI backend: http://localhost:8000 (API docs at /docs)
- Vite SPA: http://localhost:5173 — `make dev` starts FastAPI + Vite (`DOCROUTER_DEV_VITE=0` to skip UI only). Public env: `VITE_*` (see `src/config/publicEnv.ts`).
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