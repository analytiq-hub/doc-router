# Roadmap

Features to converge with doc-router-delta (`../doc-router-delta`), updated 2026-12-20.

- doc-router keeps MongoDB. Delta's Postgres-only parts (row-level security, Aurora, `LISTEN/NOTIFY`)
  are not ported; where a design depends on them, the MongoDB equivalent is named.
- Delta's connectors and plugins are not ported.
- Delta's design documents (`../doc-router-delta/docs/design/`) describe each feature as built there;
  read the one named before starting an item. An item here gets its own plan in `docs/` when work starts.
- **The website follows the product.** When an item materially changes how the DocRouter website
  (`../docrouter.github.io`, docrouter.ai) describes a feature (its docs in `_docs/`, the `products/`
  and `solutions/` pages, demos, screenshots), update the website in the same piece of work, and say so
  in the item's plan. Examples: teams instead of organizations (item 1), storage options for on-prem
  installs (item 3), how knowledge bases work (item 4).

Sizes: **S** a few days, **M** a couple of weeks, **L** longer. Items are numbered in the order they
are built.

## At a glance

| # | Item | Size | State | Delta reference |
|---|---|---|---|---|
| 1 | [Organizations renamed to teams](#1-organizations-renamed-to-teams-l) | L | Built 2026-12-20 | `docs/api_deviations.md` ("Organizations") |
| 2 | [uv instead of make](#2-uv-instead-of-make-sm) | S–M | Built 2026-12-20 | `pyproject.toml` (`[project.scripts]`), `packages/python/devtasks/` |
| 3 | [Blob storage](#3-blob-storage-ml) | M–L | Phases 1–3 built 2026-12-23 | `design/blob-stores.md`, `design/blob-storage.md` |
| 4 | [Knowledge bases as in delta](#4-knowledge-bases-as-in-delta-l) | L | Built 2026-12-20 | `design/knowledge-base.md` |
| 5 | [Server-side bulk runs and the Jobs page](#5-server-side-bulk-runs-and-the-jobs-page-m) | M |  | `design/bulk-runs.md` |
| 6 | [Stale results](#6-stale-results-sm) | S–M |  | `design/llm.md` |
| 7 | [Page counts](#7-page-counts-s) | S |  | `design/bulk-runs.md` 3.1 |
| 8 | [History retention](#8-history-retention-s) | S |  | `design/history-retention.md` |
| 9 | [Filters panel and metadata columns](#9-filters-panel-and-metadata-columns-sm) | S–M |  | `design/tag-rules.md` 3.1 |
| 10 | [Tag rules](#10-tag-rules-m) | M |  | `design/tag-rules.md` |
| 11 | [More webhook events](#11-more-webhook-events-sm) | S–M |  | `design/webhooks.md` |
| 12 | [Retention per team and tag](#12-retention-per-team-and-tag-m) | M |  | `design/retention.md` |
| 13 | [OCR boxes and click-to-find](#13-ocr-boxes-and-click-to-find-m) | M |  | `design/ocr-boxes.md` |
| 14 | [PDF viewer: range requests, linearized PDFs, annotations](#14-pdf-viewer-m) | M |  | `design/pdf-viewer.md` |
| 15 | [A diagnostics file for support](#15-a-diagnostics-file-for-support-s) | S |  | roadmap item 22 |
| 16 | [Live updates](#16-live-updates-m) | M |  | roadmap item 17 |
| 17 | [API access with an identity provider's token](#17-api-access-with-an-identity-providers-token-m) | M |  | `design/oidc-m2m.md` |
| 18 | [OpenTelemetry](#18-opentelemetry-sm) | S–M |  | `design/opentelemetry.md` |

Items 1 to 4 come first, in that order: 1 and 2 are built, 3 is next. The rest are ordered by value and
not yet committed to.

Already in doc-router, nothing to port: LLM and Textract concurrency limits, worker counts per queue,
the queues page, case prompts, the TanStack `DataTable`.

**Also done (2026-12-20), outside the numbered items:**

- `uv run db backup dev` and `uv run db restore dev backups/dev-<time>`: dumps of the local database
  (gzipped BSON per collection, with options and indexes) in the git-ignored `backups/`, as delta's
  `uv run db backup|restore`. Restore refuses a remote database, a running backend and a dump newer than
  the checkout, asks first, offers a backup, then runs the migrations.
- Settings: the API reference links to Swagger UI, ReDoc and the OpenAPI schema, as delta's API tokens
  page does.
- Dependabot alerts fixed: vite 6.4.6 (dev server remote code execution) and semver 7.8.6. `npm audit`
  still reports `quill` and `i18next` through `formiojs` (no fix available).
- The KB LLM tests (`kb_slow`) mock a chat model as the default model check requires.

**Also done (2026-12-21): delta's flow fixes of 2026-12-13** (its `096cb35`, `ad5e842`, `9198a54`;
`../doc-router-delta/docs/design/snapshot-port.md` 12), in MongoDB terms:

- **Expressions** read only the `_node[...]` views' `.json`, `.binary` and `.output`; any other
  attribute (`_node['A'].__init__.__globals__`) reached module globals, open to viewers through
  preview-expression.
- **Running a graph the caller sends is an edit** (`config.write`): a run with `revision_snapshot`,
  seeded `run_data` or a tool test, listening on the public test webhook URL (its graph validated as a
  save), and the editor's chat test. A runner without it runs the saved revision; the editor hides
  those actions for read-only users.
- **Webhook IP whitelist**: only the `N`-th `X-Forwarded-For` entry from the right is trusted
  (`FLOW_WEBHOOK_TRUST_X_FORWARDED_FOR` is now a number of proxies), never hops the client wrote.
- **Run claims fenced** by `flow_executions.claim_token`, fresh on each claim (worker, synchronous
  webhook, chat): progress, heartbeat and final writes need `status: running` and that token, so an
  attempt that recovery ended or handed to another attempt stops and records nothing.
- **Poll cursor** saved only after the run carrying its items is queued (no transaction here: a failed
  enqueue polls the items again instead of skipping them). Trigger tests (poll, schedule, the Outlook
  trigger's manual run) work on a copy of the trigger state and never save it.
- **Run files**: every execution delete (one run, a flow, a document, retention) goes through
  `ad.flows.delete_flow_executions`; a run whose resume is kept hands its files to the resume
  (`inherited_file_runs`). A sub-flow's files go under its parent run (`{parent}/sub/{id}/`), which
  deleting the parent removes; before, they were under an id no row had and were never deleted.
- **Scheduler leader lease** taken or renewed in one conditional update on the database's clock
  (`$$NOW`); a renewal that fails is not leading. Expired test webhook listeners are removed hourly.
- **At most `FLOW_WEBHOOK_SYNC_MAX_CONCURRENT` (8) synchronous webhook replies** at once per process;
  more get 429 before anything is stored.

## 1. Organizations renamed to teams (L)

Delta calls an organization a **team** (renamed there 2026-11-05). Doing the same here makes the two
products' APIs, SDKs and documents match, and makes later ports from delta mechanical. It is done
first: every item below adds code that would otherwise have to be renamed again.

**Delta's names** (`../doc-router-delta/docs/api_deviations.md`):

| doc-router | delta |
|---|---|
| `/v0/orgs/{organization_id}/...` (146 routes) | `/v0/teams/{team_id}/...` |
| `/v0/account/organizations` | `/v0/account/teams` |
| `organization_id` in bodies and responses | `team_id` |
| tokens `org_...` | tokens `doc_team_...` |
| capability `org.admin` | `team.admin` |

**Where it reaches** (files naming organizations, 2026-12-20): `app` 31, `analytiq_data` 123,
the Python SDK 11, the frontend 183, the TypeScript SDK 4, the MCP server 1. Also the `organizations`
collection and every `organization_id` field in MongoDB, the frontend routes (`/orgs/...`), the UI text,
`docs/`, the Power Automate connector definition (`docs/docrouter_power_automate_connector.yaml`) and
the flows' `org_*` picker widgets.

**Decided 2026-12-20:**

- **A clean break, no aliases.** `/v0/orgs/...`, `/v0/account/organizations`, `organization_id` in
  requests, `org_...` tokens and `org.admin` stop working in the release that renames. External clients
  (the SDKs, the MCP server, the Power Automate connector, customer scripts) move to the new names in
  that same release: a major version of the SDKs, and the break stated in the release notes.
- **Responses return only the new IDs:** `team_id`, never `organization_id`.
- **The MongoDB fields are renamed in place:** one migration in `analytiq_data/migrations/` renames the
  `organizations` collection and every `organization_id` field, and rebuilds the indexes
  (`docs/indexes.md`). No dual-read period.
- **Existing tokens keep working.** A token is found by the fingerprint of its whole string
  (`app/routes/token.py`); nothing reads the `org_` prefix, and the migration cannot rewrite a string the
  client holds. The migration renames `organization_id` on `access_tokens`, and issued tokens stay valid.
  New team tokens are issued as `doc_team_...`.
- **"Team" in the UI, the website and the Marketplace listings,** including the billing and subscription
  pages. Old frontend URLs (`/orgs/...`) are not redirected.
- **The Team plan is the Business plan** (plans: Individual, Business, Enterprise), so a team is never "of
  type team". Stripe prices still say `tier: team`; `_plan_from_stripe_tier` in `app/routes/payments.py`
  reads it as `business` until the Stripe metadata is changed.
- **Environment variables are renamed, no fallback:** `DOCROUTER_TEAM_ID`, `DOCROUTER_TEAM_API_TOKEN`,
  `MAX_TEAMS_PER_USER`, `MAX_TOTAL_TEAMS`.

**Built 2026-12-20:**

- Code, SDKs, MCP server, docs and deployment files renamed (identifiers, routes, files, UI text). The
  TypeScript SDK is 3.0.0, the MCP server 2.0.0, the Python SDK 0.2.0.
- Migration 53 (`RenameOrganizationsToTeams`) renames in place and back (`down`): the collection; top-level
  `organization_id` everywhere and in GridFS metadata, webhook payloads, queue messages and flow webhook
  routes; `org_id` in the payments and flow results/triggers collections; the plan; `org.admin`; and the
  knowledge bases' search index filter field. It drops indexes on the old fields first; index reconcile
  creates the `team_id` ones. Tried on a copy of the dev database (86 teams).
- Unchanged on purpose: historical migrations (they run before 53), Stripe metadata (`org_id`, `org_name`)
  and the stored `stripe_events`, third-party meanings (Microsoft Graph's "organization" sharing scope,
  OpenAI's organization header in the credential kinds, npm and AWS organizations).
- **Still to do:** the website (`../docrouter.github.io`); the Marketplace listing text when the next
  version is submitted (`deploy/ami/listing.md` is updated); the Stripe prices' `tier` metadata (then
  remove `_plan_from_stripe_tier`); publishing the SDKs and the MCP server. The development notebooks
  (`analytiq_data/notebooks/`) still use the old SDK names.

## 2. uv instead of make (S–M)

Replace the `makefile` (425 lines, about 60 targets) with uv, as delta does: one `pyproject.toml` at the
repository root with a `uv.lock`, and the tasks as Python commands under `[project.scripts]`, run with
`uv run <command>`. Commands work the same on macOS, Linux and Windows, and Python dependencies come from
one locked file instead of `requirements.txt`, `setup.py` and `packages/python/pyproject.toml`.

- **Delta's commands** (`../doc-router-delta/pyproject.toml`, `packages/python/devtasks/`): `uv run dev
  start`, `uv run init` (frontend dependencies), `uv run check` and `check-all` (what CI runs), `uv run
  deploy docker|kind up|down|logs`, `uv run aws-marketplace release vX.Y.Z`, `uv run pytest` and `uv run
  vitest` (a quick set by default, `pytest-all` and `vitest-all` for everything), `uv run db migrate`.
- **Map every make target** to a command or drop it: setup, dev, the deploy and Compose targets, kind,
  the test targets (`tests`, `tests-ci`, `tests-flow`, `tests-kb`, `tests-scale`, `tests-ui`, `tests-ts`,
  `vitest`), `build-vite`, the AMI and Marketplace targets, the Docker Hub build and push targets, and the
  flow node and credential dump and port tools. Existing scripts (`start-all.sh`, `deploy/scripts/*.sh`,
  `deploy/ami/aws_marketplace.py`) are called from the commands, not rewritten.
- **Update what calls make:** the GitHub workflows (`tests.yml` already sets up uv; `release.yml`), the
  Packer template (`deploy/ami/docrouter.pkr.hcl`), `deploy/scripts/deploy-kind.sh`, `CLAUDE.md`, the
  README, the `INSTALL.*` documents and `deploy/ami/README.md`.
- **The virtual environment** stays `.venv` at the repository root (uv's default for a root
  `pyproject.toml`).
- **Decide:** whether the makefile is kept for one release as thin wrappers over `uv run`, or removed at once.
- **Decided 2026-12-20:** the makefile is removed at once (no wrappers).

**Built 2026-12-20:**

- The root `pyproject.toml` declares the dependencies (what the code imports, plus uvicorn,
  python-multipart and openpyxl) and a `dev` group (pytest and its plugins, cfn-lint, the in-repo Python
  SDK, editable); `uv.lock` was made from the versions installed by the old `requirements.txt`, so no
  version changed. Python 3.12 to 3.14. Packages nothing imports were dropped (passlib, mongomock-motor,
  typer, httpx-sse, legacy-cgi); the full suite passes in an environment made from `uv.lock` alone.
- Commands (`packages/python/devtasks/`, `uv run <command> -h`): `init`, `dev`, `tests` (python, ci, kb,
  flow, scale, all, ts, vitest, ui, ami, aws-cfn), `build` (vite, images), `deploy` (compose, kind), `ami`,
  `aws-marketplace`, `db`, `flow-port`, `sdk` (the Python SDK: test, build, publish).
- Removed: the makefile, `packages/python/sdk/makefile`, `requirements.txt`, `setup.py`,
  `packages/python/pyproject.toml` (its pytest settings moved to the root), `list_modules.py`.
- The backend image installs `uv export --no-dev` of `uv.lock`; the SDK integration tests build their
  backend the same way; CI runs `uv run tests ci` and `uv run tests ts`; the listing's AMI build command
  is `uv run ami build {version}`. Docs, `CLAUDE.md` and comments name the `uv run` commands; dated plan
  documents keep the make targets they recorded.
- **Kept as `uv run deploy compose|kind`** (decided 2026-12-20), as delta keeps `deploy docker|kind`: a
  project script named `kind` would come first on PATH inside `uv run` and shadow the real `kind`, which
  the kind scripts call.
- The README has a Development section (`uv run init`, `dev`, `tests`), the current tech stack and the
  migrations guide's path.
- **Still to do:** the website's install instructions, with the release; CI's first run with
  `uv run tests ci` and `uv run tests ts` (the next pull request or release tag).

## 3. Blob storage (M–L)

Move document files, OCR output and flow files out of GridFS into a blob store: the install's S3
bucket (`AWS_S3_BUCKET_NAME`) or a local disk (`LOCAL_BLOB_ROOT`), laid out as delta lays out its
blobs. `uv run blobstore migrate` copies an install's existing GridFS files to the store, and
`uv run blobstore purge`, run separately, deletes them from GridFS; `migrate --from local|s3 --to s3|local` moves an
install from one backend to the other.

- **The plan:** [blob_storage_backend_plan.md](blob_storage_backend_plan.md), revised 2026-12-22.
- **Decided 2026-12-22:** two backends, one per install, S3 the default (as delta's `S3BlobStore` and
  `LocalBlobStore`; no GridFS backend, MinIO, Azure or GCS); one bucket per install, from the
  environment (the System > AWS bucket setting is removed); delta's key layout,
  `<env>/teams/<team_id>/docs/<doc_id>/…` and `…/flows/…`, on both; Textract reads stored PDFs in
  place on S3 and from a scratch copy on a local disk; no store identity check (unlike delta); existing files are copied by one command (from
  GridFS, or from the other backend) and deleted from the source by another, not by a background task.
- **Taken from delta** (`analytiq_data/blobstore/`, `design/blob-stores.md`): the key layout and the
  environment prefix check, the local store, the deletion
  outbox and sweeper, the test isolation with moto and the contract tests on every backend.
- Update [flow_ocr_cache_plan.md](flow_ocr_cache_plan.md) to build on the store instead of a new
  GridFS bucket.

## 4. Knowledge bases as in delta (L)

Move to delta's model ([design/knowledge-base.md](../../doc-router-delta/docs/design/knowledge-base.md)):
**one index per team, searched by scope**, and a knowledge base is a **saved scope**.

| | doc-router today | After this item (as delta) |
|---|---|---|
| Knowledge bases | Many, each its own collection of vectors, defined by tags | A saved scope: name, description, scope (tags, cases, documents, a filter), chat system prompt, preferred model. Nothing is copied |
| What is indexed | Every document with a KB's tags; a document in three KBs three times | Documents with a **kept tag** (up to a page limit), and scopes **prepared** for a search; each document once |
| Filter data | A snapshot of tags, upload date and metadata on every vector | None: the scope is resolved to document ids at query time |
| Embedding model and chunking | Per KB | Per team; a change re-indexes in the background |
| Index lifetime | Forever, plus a periodic reconcile | Kept-tag documents while they have the tag; prepared documents until unused for a period (**eviction**, default 30 days) |
| Chat | Threads stored on the server | Stateless: the browser keeps the history and sends it; streamed, with numbered citations to a document's page |

**What to build:**

- **The index:** chunks and embeddings per document per team, chunked and embedded once; identical chunk
  text reuses its embedding (doc-router's `embedding_cache` already does this).
- **Kept tags** with page limits (delta: 5,000 pages per tag, 50,000 across the team; the earliest tagged
  documents that fit are kept), and **eviction** of documents prepared for a search and unused.
- **Scopes and preparing them:** coverage of a scope (what is indexed, what needs OCR and how many pages),
  and Prepare, which OCRs and indexes the rest, asking first above a page threshold. A scope is capped in
  pages (delta: 5,000). Needs page counts (item 7, pulled forward as far as this item needs).
- **Knowledge bases as saved scopes,** keeping `/v0/teams/{team}/knowledge-bases/...` and `kb_id`, so
  prompts, flows (`kb_tool`) and the agent keep naming one.
- **Screens:** a Search page (build a scope, search it, save it as a knowledge base), an Ask tab on the
  Search page, the case page and a knowledge base, and the Knowledge base settings card (model, chunking,
  kept tags with their documents and pages).

**MongoDB, not Postgres.** Delta searches with an exact vector scan and `tsvector` in SQL, fused by
reciprocal rank. Here: keep Atlas Search's `$rankFusion` over `$vectorSearch` and `$search`, with
`$vectorSearch` filtered to the scope's document ids (`document_id` as a filter field of the vector index,
`exact: true` when the scope is small enough), so one vector index serves the team instead of one per KB.
Check that the Community Edition installs (`mongodb_community_edition_install.md`) support this.

**Built 2026-12-20** ([knowledge_base_scope_plan.md](knowledge_base_scope_plan.md), with the decisions
and the deviations from delta):

- Existing knowledge bases became saved scopes of their tags and keep nothing: their documents are
  indexed when a search prepares the scope (migration 54).
- The per-KB embedding and chunking fields were removed from the API, not accepted and ignored.
- Chat is stateless; chunking is delta's; Titan V2 is the default embedding model (OpenAI's models are
  offered too).
- Screens: the Search page, the knowledge base list, page and dialog, the case page's Search and Ask tabs,
  the Knowledge base settings with kept tags, a document's index status and the prompt's knowledge field.
- Still to do: the default limits checked against real case and tag sizes.

## 5. Server-side bulk runs and the Jobs page (M)

Bulk OCR and prompt runs as tracked server-side runs: an estimate first, then pause, resume, cancel,
retry failed and delete; jobs at a lower queue priority than interactive work; "Run missing", "Run
stale only" and "Run again"; several prompts at once, by prompt tag or by the documents' own tags.
Today `DocumentBulkRunOCR` and `DocumentBulkRunLLM` loop in the browser: a closed tab stops the run
and nothing records it.

## 6. Stale results (S–M)

Mark a result stale when its prompt or schema version changes, so bulk runs can redo only the stale
ones (item 5). Check first what doc-router already records about the prompt version of a result.

## 7. Page counts (S)

`pages_counted` on a document, set at upload, conversion and OCR. Feeds the knowledge base limits
(item 4), the bulk estimates (item 5) and usage.

## 8. History retention (S)

A sysadmin sets how long bulk runs, LLM output, flow executions, the webhook delivery log and failed
jobs are kept; an hourly cleanup deletes the rest. Folds in `flow_execution_pruning_plan.md`.

## 9. Filters panel and metadata columns (S–M)

Any number of filters on Documents and Cases (path, extension, any metadata key, the case's fields,
tags), kept in the URL; a metadata column picker from the keys in use. One filter shared by the list,
the bulk actions (item 5), tag rules (item 10) and knowledge base scopes (item 4). Compare with today's
document search before starting.

## 10. Tag rules (M)

Named rules give tags to new documents from their name, metadata and case; "Save as rule" from the
filter (item 9); import and export as JSON. In delta rules apply only to what connectors create; here
they must apply to uploads, email intake and flows instead.

## 11. More webhook events (S–M)

From 4 events to delta's set: add `ocr.completed`, `ocr.error`, `bulk_run.completed`,
`document.deleted` and a test event; Standard Webhooks signatures, secret rotation, backoff for a dead
endpoint, and a Deliveries tab.

## 12. Retention per team and tag (M)

A period per team and per tag after which results (and optionally the documents) are deleted, plus a
bulk delete confirmed by typing the count.

## 13. OCR boxes and click-to-find (M)

OCR output stored as PAGE XML pages for every engine; the box overlay drawn from them; a result's
value, clicked, is found and highlighted on the PDF. The viewer draws Textract boxes today.

## 14. PDF viewer (M)

Range requests on the file route (served from the blob store, item 3), PDFs linearized when stored (and
a backfill), annotations saved as a copy.

## 15. A diagnostics file for support (S)

A sysadmin downloads a zip with recent logs, versions (image tag, AMI ID), queue state and settings with
every secret removed, and sends it to us. Fits the Marketplace AMI. Not built in delta either.

## 16. Live updates (M)

One WebSocket per tab that says *what changed*; the page refetches through the existing routes, and
polling stays the fallback. Delta's design uses Postgres `LISTEN/NOTIFY`; here, MongoDB change streams
(they need a replica set). Not built in delta either.

## 17. API access with an identity provider's token (M)

API clients authenticate with Okta or Entra access tokens (client credentials), with admin pages for the
providers and the clients. When a customer asks.

## 18. OpenTelemetry (S–M)

Traces and metrics, off by default. When a customer asks.
