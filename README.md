# [Smart Document Router](https://docrouter.ai)

[![CI](https://github.com/analytiq-hub/doc-router/actions/workflows/ci.yml/badge.svg)](https://github.com/analytiq-hub/doc-router/actions/workflows/ci.yml)

The [Smart Document Router](https://docrouter.ai) is an open source document processing data layer. 
* It ingests unstructured docs through [REST APIs](https://docrouter.ai/docs/rest-api/) and integrations from faxes, emails, and ERPs.
* It processes documents at scale with OCR and LLMs
* And it chunks, embeds, and organizes documents into queriable [knowledge bases](https://docrouter.ai/docs/knowledge-bases/)

The Document Router is designed to work standalone or with a human-in-the-loop, and can process `medical, insurance, financial, supply chain, and legal documents`.

It acts as a system of record for the `extraction schemas` and `prompts`, and it is portable over all major clouds and LLM providers.

A [Document Agent](https://docrouter.ai/docs/document-agent/) is available to configure prompts and extractions, and to review processed results.

# Quick start (Docker)

Requires Docker on Linux, macOS, or Windows (WSL).

```bash
curl -fsSL https://raw.githubusercontent.com/analytiq-hub/doc-router/main/tools/run-doc-router-docker.sh | bash -s -- up
```

```bash
curl -fsSL https://raw.githubusercontent.com/analytiq-hub/doc-router/main/tools/run-doc-router-docker.sh | bash -s -- down
```

The script prints URLs and sign-in credentials after `up`. More detail: [Docker setup](./docs/INSTALL.docker.md), [docrouter_docker](./docs/docrouter_docker.md), and [`tools/run-doc-router-docker.sh`](./tools/run-doc-router-docker.sh).

# Development

Needs [uv](https://docs.astral.sh/uv/), Node.js 24, MongoDB and a `.env` at the repository root
([.env.example.local](./.env.example.local)). `uv run` installs the Python dependencies (`uv.lock`)
into `.venv` before every command.

```bash
uv run init     # first-time setup: TypeScript packages, the flows Code node runtime
uv run dev      # migrations, FastAPI (:8000), the worker and the Vite frontend (:5173)
uv run tests    # the Python tests (uv run tests -h lists the other sets)
```

Every command has `-h`; they are listed under `[project.scripts]` in [pyproject.toml](./pyproject.toml).
Step by step: [Local Development Setup](./docs/INSTALL.local_devel.md).

# Tech stack
* React, Vite, TailwindCSS, shadcn/ui, React Flow
* FastAPI, with session cookies and OAuth
* MongoDB
* Pydantic
* LiteLLM
* OpenAI, Anthropic, Gemini, Vertex AI for GCP, AWS Bedrock, xAI, OpenRouter...

[PyData Boston DocRouter Slides](https://docs.google.com/presentation/d/14nAjSmZA1WGViqSk5IZuzggSuJZQPYrwTGsPjO6FPfU) (Feb '24) have more details about tech stack, and how Cursor AI was used to build the DocRouter.

# User Experience
![Document List](https://docrouter.ai/assets/images/files.png)
![Document Agent](https://docrouter.ai/assets/images/document_agent.png)

# Example Deployment
![Smart Document Router](https://docrouter.ai/assets/images/doc-router-arch.png)

# Presentations
* [Smart Document Router Slides](https://docs.google.com/presentation/d/1wU0jtcXnqCu5nxaRRCp7D37Q63i4gr-4ASdUhO__tM8) from Boston PyData, Spring 2025
* [DocRouter.AI: Adventures in CSS and AI Coding](https://www.linkedin.com/pulse/docrouterai-adventures-css-ai-coding-andrei-radulescu-banu-oswxe), Summer 2025

# Docs
* Installation
  * [Local Development Setup](./docs/INSTALL.local_devel.md)
  * [Docker Setup](./docs/INSTALL.docker.md)
  * [AWS Setup](./docs/INSTALL.aws.md)
* Development
  * [Environment Variables Guide](./docs/env.md)
  * [Database Migrations Guide](./packages/python/analytiq_data/migrations/MIGRATIONS.md)

