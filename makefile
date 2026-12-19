SHELL := /bin/bash

# Container registry configuration
REGISTRY ?= ghcr.io/analytiq-hub
FRONTEND_IMAGE = $(REGISTRY)/doc-router-frontend
BACKEND_IMAGE = $(REGISTRY)/doc-router-backend
IMAGE_TAG ?= latest
export IMAGE_TAG
DOCKERFILE = deploy/shared/docker/Dockerfile
# Build args for frontend (PUBLIC_API_URL is baked into the Vite SPA at build time)
PUBLIC_API_URL ?= http://localhost:8000
NODE_ENV ?= production

help:
	@echo "Available make targets:"
	@echo ""
	@echo "  make help                    - Show this help message"
	@echo ""
	@echo "Development:"
	@echo "  make dev                     - Start FastAPI + Vite SPA (./start-all.sh)"
	@echo ""
	@echo "Setup & Installation:"
	@echo "  make setup                   - Interactive menu: Python, TypeScript, Dev (both), Kubernetes, or UI setup"
	@echo "  make setup-dev               - Set up both Python and TypeScript (full dev environment)"
	@echo "  make setup-python            - Set up Python virtual environment and dependencies"
	@echo "  make setup-typescript        - Install and build all TypeScript packages"
	@echo "  make setup-kind              - Set up Kubernetes kind cluster"
	@echo "  make setup-ui                - Set up UI test environment"
	@echo ""
	@echo "Deployment (Interactive):"
	@echo "  make deploy                  - Interactive menu: Local, Docker Compose, or Kubernetes"
	@echo ""
	@echo "Deployment (Direct):"
	@echo "  make deploy-local-dev        - Deploy to local development environment"
	@echo "  make deploy-compose          - Deploy to Docker Compose (builds images)"
	@echo "  make deploy-compose-embedded - Deploy to Docker Compose with embedded MongoDB (builds images)"
	@echo "  make deploy-kind             - Deploy to Kubernetes kind cluster"
	@echo ""
	@echo "Shutdown (Interactive):"
	@echo "  make down                    - Interactive menu: Stop containers or remove volumes"
	@echo ""
	@echo "Shutdown (Direct):"
	@echo "  make logs                    - Follow Docker Compose logs with timestamps"
	@echo "  make down-compose            - Stop Docker Compose containers"
	@echo "  make down-compose-clean      - Stop Docker Compose and remove volumes"
	@echo "  make down-kind               - Uninstall doc-router from Kind cluster (keeps cluster running)"
	@echo "  make destroy-kind            - Delete the Kind cluster entirely"
	@echo ""
	@echo "Testing:"
	@echo "  make tests                   - Run Python unit tests (fast, excludes kb_slow)"
	@echo "  make tests-ci                - Run the CI sample of Python tests (marked ci, no Word cases; ~1 min)"
	@echo "  make tests-ami               - Check the AMI scripts locally on Docker (first boot, install, cleanup)"
	@echo "  make ami VERSION=vX.Y.Z      - Build the AWS Marketplace AMI with Packer (seller account)"
	@echo "  make aws-marketplace-release VERSION=vX.Y.Z - Release a version on AWS Marketplace (also -check, -diff, -submit, ...)"
	@echo "  make aws-marketplace-status  - The AWS Marketplace product's versions and change sets in progress"
	@echo "  make tests-flow              - Run flow engine tests only"
	@echo "  make flow-node-dump          - Dump upstream integration nodes to tools/flow_node_dump.jsonl (override UPSTREAM_NODES_ROOT, FLOW_DUMP_SUBDIRS)"
	@echo "  make flow-node-port          - Emit DocRouter packages from tools/flow_node_dump.jsonl"
	@echo "  make credential-dump         - Dump n8n credential classes to tools/credential_dump.jsonl (needs built ../n8n/packages/nodes-base)"
	@echo "  make credential-port         - Generate schemas/credential-kinds/*.json from tools/credential_dump.jsonl (optional CREDENTIAL_PORT_ARGS)"
	@echo "  make tests-kb                - Run slow KB integration tests (real search indexes)"
	@echo "  make tests-scale             - Run Python scale tests"
	@echo "  make tests-all               - Run all Python tests"
	@echo "  make tests-ui                - Run Puppeteer UI tests (needs dev on :5173 or BASE_URL)"
	@echo "  make tests-ui-debug          - Run UI tests in debug mode"
	@echo "  make tests-ts                - Run TypeScript SDK and MCP tests"
	@echo "  make vitest                  - Run frontend Vitest unit tests (flows schema helpers, etc.)"
	@echo "  make build-vite              - Typecheck and production-build the Vite SPA (dist-vite/)"
	@echo ""
	@echo "Cleanup:"
	@echo "  make clean                   - Remove Python virtual environment"

setup:
	@if ! command -v gum &> /dev/null; then \
		echo "Error: gum is not installed. Please install it first:"; \
		echo "  On macOS: brew install gum"; \
		echo "  On Linux: See https://github.com/charmbracelet/gum#installation"; \
		exit 1; \
	fi; \
	choice=$$(gum choose --header "Select setup target:" \
		"Development Environment (Python + TypeScript)" \
		"Python Environment" \
		"TypeScript Packages" \
		"Kubernetes (kind)" \
		"UI Test Environment"); \
	case "$$choice" in \
		"Development Environment (Python + TypeScript)") \
			$(MAKE) setup-dev;; \
		"Python Environment") \
			$(MAKE) setup-python;; \
		"TypeScript Packages") \
			$(MAKE) setup-typescript;; \
		"Kubernetes (kind)") \
			$(MAKE) setup-kind;; \
		"UI Test Environment") \
			$(MAKE) setup-ui;; \
		*) \
			echo "No selection made or cancelled."; \
			exit 1;; \
	esac

setup-python:
	# Create and activate virtual environment if it doesn't exist
	if [ ! -d ".venv" ]; then \
		echo "Creating virtual environment..." ; \
		python3 -m venv .venv ; \
	fi ; \
	source .venv/bin/activate ; \
	# Install uv if not already installed
	if ! command -v uv &> /dev/null; then \
		echo "Installing uv..." ; \
		curl -LsSf https://astral.sh/uv/install.sh | sh ; \
	fi ; \
	# Install build dependencies
	uv pip install hatchling ; \
	# Install packages in order
	uv pip install -r packages/python/requirements.txt ; \
	uv pip install -e packages/python/sdk ; \
	# CPython WASI build for the flows Code node sandbox (pinned, SHA-256 checked)
	(cd packages/python && ../../.venv/bin/python -m analytiq_data.flows.code_runner.python_wasi) ; \
	# Ensure test dependencies are installed
	uv pip install pytest-asyncio pytest-cov pytest-xdist pytest-timeout

setup-dev: setup-python setup-typescript

sync-branding:
	chmod +x scripts/sync-branding.sh
	./scripts/sync-branding.sh

deploy-dev: setup-python
	cp .env packages/typescript/frontend/.env.local
	$(MAKE) sync-branding
	./start-all.sh

# Local dev stack: FastAPI + Next (3000) + optional Vite (5173). Same as deploy-local-dev without the gum menu.
dev:
	cp .env packages/typescript/frontend/.env.local
	$(MAKE) sync-branding
	./start-all.sh

setup-typescript: setup-python
	# Install and build all TypeScript packages
	cd packages/typescript/sdk && npm install && npm run build
	# --no-save links the in-repo SDK even if its version is not yet published to npm
	cd packages/typescript/mcp && npm install --no-save ../sdk && npm run build
	cd packages/typescript/frontend && npm install

# Legacy deployment
#deploy:
#	# Use .env for runtime env vars without baking them into images
#	docker compose down ; \
#	docker compose --env-file .env up -d --build

deploy:
	@if ! command -v gum &> /dev/null; then \
		echo "Error: gum is not installed. Please install it first:"; \
		echo "  On macOS: brew install gum"; \
		echo "  On Linux: See https://github.com/charmbracelet/gum#installation"; \
		exit 1; \
	fi; \
	choice=$$(gum choose --header "Select deployment target:" \
		"Local Development" \
		"Docker Compose (build images)" \
		"Docker Compose (Embedded MongoDB, build images)" \
		"Kubernetes (kind)"); \
	case "$$choice" in \
		"Local Development") \
			$(MAKE) deploy-local-dev;; \
		"Docker Compose (build images)") \
			$(MAKE) deploy-compose;; \
		"Docker Compose (Embedded MongoDB, build images)") \
			$(MAKE) deploy-compose-embedded;; \
		"Kubernetes (kind)") \
			$(MAKE) deploy-kind;; \
		*) \
			echo "No selection made or cancelled."; \
			exit 1;; \
	esac

define merge_env
	awk -F= '!/^[[:space:]]*#/ && /=/ { vals[$$1] = $$0 } END { for (k in vals) print vals[k] }' $(1) $(2) > deploy/compose/.env
endef

deploy-local-dev:
	cp .env packages/typescript/frontend/.env.local
	$(MAKE) sync-branding
	./start-all.sh

deploy-compose:
	@./scripts/check-app-secret-env.sh .env
	$(call merge_env,.env,.env.compose)
	cd deploy/compose && \
	docker compose -f docker-compose.yml --env-file .env build && \
	docker compose -f docker-compose.yml down && \
	docker compose -f docker-compose.yml --env-file .env up -d

deploy-compose-embedded:
	@./scripts/check-app-secret-env.sh .env
	@# MongoDB passwords live in .env.compose.embedded (kept across deploys; deploy/compose/.env is rebuilt)
	@./deploy/compose/mongodb/generate-env.sh .env.compose.embedded
	$(call merge_env,.env,.env.compose.embedded)
	@./deploy/compose/mongodb/check-legacy-volume.sh deploy/compose/docker-compose.embedded.yml deploy/compose/.env
	cd deploy/compose && \
	docker compose -f docker-compose.embedded.yml --env-file .env build && \
	docker compose -f docker-compose.embedded.yml down && \
	docker compose -f docker-compose.embedded.yml --env-file .env up -d


down:
	@if ! command -v gum &> /dev/null; then \
		echo "Error: gum is not installed. Please install it first:"; \
		echo "  On macOS: brew install gum"; \
		echo "  On Linux: See https://github.com/charmbracelet/gum#installation"; \
		exit 1; \
	fi; \
	choice=$$(gum choose --header "Select shutdown target:" \
		"Docker Compose (stop containers)" \
		"Docker Compose (stop and remove volumes)" \
		"Kubernetes (kind) — uninstall app" \
		"Kubernetes (kind) — destroy cluster"); \
	case "$$choice" in \
		"Docker Compose (stop containers)") \
			$(MAKE) down-compose;; \
		"Docker Compose (stop and remove volumes)") \
			$(MAKE) down-compose-clean;; \
		"Kubernetes (kind) — uninstall app") \
			$(MAKE) down-kind;; \
		"Kubernetes (kind) — destroy cluster") \
			$(MAKE) destroy-kind;; \
		*) \
			echo "No selection made or cancelled."; \
			exit 1;; \
	esac

logs:
	cd deploy/compose && docker compose logs -f --timestamps

down-compose:
	cd deploy/compose; \
	docker compose -f docker-compose.yml down 2>/dev/null || true; \
	docker compose -f docker-compose.embedded.yml down 2>/dev/null || true

down-compose-clean:
	cd deploy/compose; \
	docker compose -f docker-compose.embedded.yml down -v 2>/dev/null || true; \
	docker compose -f docker-compose.yml down -v 2>/dev/null || true; \
	docker volume rm compose_doc-router-local-mongodb compose_doc-router-local-mongodb-configdb 2>/dev/null || true; \
	echo "Removed containers and volumes"

setup-kind:
	./deploy/scripts/setup-kind.sh

deploy-kind:
	./deploy/scripts/deploy-kind.sh

down-kind:
	./deploy/scripts/down-kind.sh

destroy-kind:
	./deploy/scripts/destroy-kind.sh

tests: setup-python
	. .venv/bin/activate && pytest -n auto -m "not kb_slow" packages/python/tests/

# Representative sample (tests marked `ci`, no Word cases) that finishes within about a minute; run by CI.
tests-ci: setup-python
	. .venv/bin/activate && pytest -n auto -m "ci and not word and not kb_slow" packages/python/tests/

tests-flow: setup-python
	. .venv/bin/activate && pytest -q packages/python/tests/flows/

# Repository root (directory containing this makefile). Paths below work with `make -f /abs/path/makefile`.
_DOC_ROUTER_ROOT := $(abspath $(dir $(firstword $(MAKEFILE_LIST))))

# Sibling upstream checkout with a built packages/nodes-base/dist (pnpm install && pnpm build).
UPSTREAM_NODES_ROOT ?= $(abspath $(_DOC_ROUTER_ROOT)/../n8n)

FLOW_DUMP_SUBDIRS ?= packages/nodes-base/dist/nodes

flow-node-dump:
	mkdir -p tools
	tmp=$$(mktemp); \
	trap 'rm -f "$$tmp"' EXIT; \
	FLOW_DUMP_SUBDIRS="$(FLOW_DUMP_SUBDIRS)" node --disable-warning=DEP0040 tools/dump_nodes.js --upstream-root "$(UPSTREAM_NODES_ROOT)" > "$$tmp" && \
	mv -f "$$tmp" tools/flow_node_dump.jsonl

flow-node-port: setup-python
	. .venv/bin/activate && python tools/port_nodes.py tools/flow_node_dump.jsonl --validate

credential-dump:
	mkdir -p tools
	tmp=$$(mktemp); \
	trap 'rm -f "$$tmp"' EXIT; \
	node --disable-warning=DEP0040 tools/dump_credentials.js \
		--n8n-nodes-base "$(UPSTREAM_NODES_ROOT)/packages/nodes-base" > "$$tmp" && \
	mv -f "$$tmp" tools/credential_dump.jsonl

# Extra CLI args for port_credentials.py (e.g. CREDENTIAL_PORT_ARGS=--limit 50 --dry-run).
CREDENTIAL_PORT_ARGS ?=

credential-port: setup-python
	. .venv/bin/activate && PYTHONPATH=packages/python python tools/port_credentials.py tools/credential_dump.jsonl \
		--out schemas/credential-kinds $(CREDENTIAL_PORT_ARGS)

tests-kb: setup-python
	. .venv/bin/activate && pytest -v -m "kb_slow" packages/python/tests/

tests-scale: setup-python
	. .venv/bin/activate && pytest packages/python/tests_scale

tests-all: tests tests-kb tests-scale

setup-ui:
	cd tests-ui && npm install
	cd tests-ui && npx puppeteer browsers install chrome

tests-ui: setup-ui
	cd tests-ui && BASE_URL=$${BASE_URL:-http://localhost:5173} npm run test:ui

tests-ui-debug: setup-ui
	cd tests-ui && BASE_URL=$${BASE_URL:-http://localhost:5173} npm run test:ui:debug

tests-ts:
	cd packages/typescript/sdk && npm install && npm run test:all
	cd packages/typescript/mcp && npm install && npm run test

vitest:
	cd packages/typescript/frontend && npm install && npm test

build-vite:
	cd packages/typescript/frontend && npm run typecheck && npm run build

# AWS Marketplace AMI (deploy/ami/README.md). Needs packer and `aws sso login --profile $(AMI_AWS_PROFILE)`.
#   make ami VERSION=v54.0.0                       # bundle from the GitHub release (the normal case)
#   make ami VERSION=v54.0.0 AMI_BUNDLE=local      # bundle from this checkout (testing; images must exist)
AMI_DIR := deploy/ami
AMI_VARS ?= $(abspath ../analytiq-terraform/applications/marketplace/ami.pkrvars.hcl)
AMI_BUNDLE ?= release
# AWS CLI profile for the seller account (override: make ami AMI_AWS_PROFILE=...)
AMI_AWS_PROFILE ?= analytiq-marketplace-admin
AMI_BUNDLE_FILE = $(abspath $(AMI_DIR)/dist/docrouter-ami-bundle-$(VERSION).tar.gz)
AMI_RELEASES := https://github.com/analytiq-hub/doc-router/releases/download

ami-bundle:
	@test -n "$(VERSION)" || { echo "usage: make $@ VERSION=vX.Y.Z [AMI_BUNDLE=local]"; exit 2; }
	@mkdir -p $(AMI_DIR)/dist
ifeq ($(AMI_BUNDLE),local)
	$(AMI_DIR)/build-bundle.sh $(VERSION) $(AMI_DIR)/dist
else
	cd $(AMI_DIR)/dist && curl -fsSLO $(AMI_RELEASES)/$(VERSION)/docrouter-ami-bundle-$(VERSION).tar.gz \
	  && curl -fsSLO $(AMI_RELEASES)/$(VERSION)/docrouter-ami-bundle-$(VERSION).tar.gz.sha256 \
	  && shasum -a 256 -c docrouter-ami-bundle-$(VERSION).tar.gz.sha256
endif

ami-validate: ami-bundle
	cd $(AMI_DIR) && packer init . && packer validate -var version=$(VERSION) -var bundle=$(AMI_BUNDLE_FILE) -var-file=$(AMI_VARS) .

ami: ami-validate
	cd $(AMI_DIR) && AWS_PROFILE=$(AMI_AWS_PROFILE) packer build -var version=$(VERSION) -var bundle=$(AMI_BUNDLE_FILE) -var-file=$(AMI_VARS) .

# AWS Marketplace releases (deploy/ami/aws_marketplace.py; deploy/ami/README.md, "Releasing an AMI"). Each step
# is safe to rerun and asks before changing anything in AWS (ARGS=--yes skips the question):
#   make aws-marketplace-release VERSION=vX.Y.Z   (check, build, stack tests, upload, diff, submit)
#   make aws-marketplace-<check|build|upload|diff|validate|submit|restrict> VERSION=vX.Y.Z [ARGS=...]
#   make aws-marketplace-status
aws-marketplace-status:
	python3 $(AMI_DIR)/aws_marketplace.py status

aws-marketplace-%:
	@test -n "$(VERSION)" || { echo "usage: make aws-marketplace-$* VERSION=vX.Y.Z" >&2; exit 2; }
	AMI_AWS_PROFILE=$(AMI_AWS_PROFILE) python3 $(AMI_DIR)/aws_marketplace.py $* $(VERSION) $(ARGS)

# Local checks of the AMI scripts on Docker, no AWS: first boot + stack, then the Packer provisioners.
tests-ami:
	$(AMI_DIR)/test/check-nginx-sync.sh
	$(AMI_DIR)/test/local-test.sh
	$(AMI_DIR)/test/install-test.sh

# The CloudFormation template launched in the test account (billed: an instance, a bucket, a VPC; a few
# cents per run): create, check, update (instance kept), delete. Needs `aws sso login --profile analytiq-test-admin`.
#   make tests-aws-cfn AMI=ami-... [REGION=eu-west-1] [KMS=1]
tests-aws-cfn:
	@test -n "$(AMI)" || { echo "usage: make $@ AMI=ami-... [REGION=us-east-1] [KMS=1]"; exit 2; }
	$(AMI_DIR)/test/cfn-test.sh up $(AMI) $(or $(REGION),us-east-1) $(if $(KMS),--kms) \
	  && $(AMI_DIR)/test/cfn-test.sh check && $(AMI_DIR)/test/cfn-test.sh update; \
	  status=$$?; $(AMI_DIR)/test/cfn-test.sh down; exit $$status

clean:
	rm -rf .venv

# DockerHub targets
dockerhub-build-frontend:
	@echo "Building frontend image: $(FRONTEND_IMAGE):$(IMAGE_TAG)"
	@echo "Using PUBLIC_API_URL=$(PUBLIC_API_URL)"
	@echo "Note: Vite SPA (nginx). Override with: make dockerhub-build-frontend PUBLIC_API_URL=your-url"
	docker build -t $(FRONTEND_IMAGE):$(IMAGE_TAG) \
		--target runner \
		--build-arg PUBLIC_API_URL=$(PUBLIC_API_URL) \
		--build-arg NODE_ENV=$(NODE_ENV) \
		-f $(DOCKERFILE) .

dockerhub-build-backend:
	@echo "Building backend image: $(BACKEND_IMAGE):$(IMAGE_TAG)"
	docker build -t $(BACKEND_IMAGE):$(IMAGE_TAG) \
		--target backend \
		-f $(DOCKERFILE) .

dockerhub-build: dockerhub-build-frontend dockerhub-build-backend
	@echo "✅ Both images built successfully"

dockerhub-push-frontend: dockerhub-build-frontend
	@echo "Pushing frontend image: $(FRONTEND_IMAGE):$(IMAGE_TAG)"
	docker push $(FRONTEND_IMAGE):$(IMAGE_TAG)

dockerhub-push-backend: dockerhub-build-backend
	@echo "Pushing backend image: $(BACKEND_IMAGE):$(IMAGE_TAG)"
	docker push $(BACKEND_IMAGE):$(IMAGE_TAG)

dockerhub-push: dockerhub-push-frontend dockerhub-push-backend
	@echo "✅ Both images pushed successfully to DockerHub"

dockerhub-build-push: dockerhub-build dockerhub-push
	@echo "✅ Build and push complete!"

.PHONY: help dev deploy-dev tests tests-ci tests-kb tests-aws-cfn setup setup-dev setup-python setup-typescript setup-kind setup-ui tests-ts vitest deploy deploy-compose deploy-compose-embedded deploy-kind down logs down-compose down-compose-clean down-kind destroy-kind dockerhub-build dockerhub-build-frontend dockerhub-build-backend dockerhub-push dockerhub-push-frontend dockerhub-push-backend dockerhub-build-push clean flow-node-dump flow-node-port credential-dump credential-port
