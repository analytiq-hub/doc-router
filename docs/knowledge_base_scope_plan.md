# Knowledge bases as in doc-router-delta: one index, searched by scope

Roadmap item 4 ([roadmap.md](roadmap.md)). Plan written 2026-12-20; decisions taken the same day.
Phases 1 to 4 built 2026-12-20, except the website pages (with the release).

**The rule: feature for feature with delta, on MongoDB.** The routes, their request and response
shapes, the team settings, the behaviour and the screens are delta's
([`../doc-router-delta/docs/design/knowledge-base.md`](../../doc-router-delta/docs/design/knowledge-base.md),
"the design" below, sections 1 to 13). What differs is the storage and search engine (MongoDB and
MongoDB Search instead of Postgres and pgvector), and the few points in "Deviations" at the end. When
delta's knowledge base changes, this one changes the same way.

## 1. What changes

| | doc-router before | Now (as delta) |
|---|---|---|
| Knowledge bases | Many, each its own `kb_vectors_<kb>` collection, defined by tags | A **saved scope**: name, description, scope, chat system prompt, preferred chat model. Nothing is copied |
| What is indexed | Every document with a KB's tags, once per KB | Documents with a **kept tag** (up to a page limit) and scopes **prepared** for a search; each document once |
| Settings | Per KB (chunker, size, overlap, embedding model, reconcile) | Per team, `teams.kb_config` (design section 3, "Settings") |
| Chunking | doc-router's `indexing.py` (characters, Textract markdown) | Delta's `chunking.py`: presets `standard` / `short` / `long` or custom, estimated tokens (4 characters), OCR pages in, tables cut by rows (design section 6) |
| Filter data | A metadata snapshot on every vector | None: the scope becomes document ids at query time |
| Index lifetime | Forever, plus reconcile | Kept documents while kept; prepared ones until unused for `eviction_days` |
| Chat | Threads stored on the server | **Stateless**: the caller sends the earlier messages; the browser keeps the history |
| Prompts | `kb_id` on a prompt version | `knowledge`: a knowledge base, optionally only the document's case (design section 12) |

## 2. Decisions (2026-12-20)

1. **Feature parity with delta**, different back end (this document).
2. **Existing knowledge bases become saved scopes of their tags and keep nothing**: their documents are
   indexed when a search prepares the scope. The `kb_vectors_*` collections, `document_index`,
   `embedding_cache` and the reconcile state are dropped (migration 54).
3. **The per-KB settings are removed from the API** (no accept-and-ignore): chunker, sizes, embedding
   model, coalesce, reconcile, `min_vector_score`, the reconcile routes. Same release as the teams
   rename (TypeScript SDK 3.0.0, MCP server 2.0.0, Python SDK 0.2.0, none published yet).
4. **Chat is stateless**, as delta. The KB thread routes go; the document agent's threads stay.
5. **Chunking is delta's**, ported as is.

## 3. Data (MongoDB)

| Collection | Delta's table | Fields |
|---|---|---|
| `teams.kb_config` | `teams.kb_config` | Delta's `KbConfig`, merged over the defaults on read |
| `kb_docs` | `doc_kb` | `_id` = document id; `team_id`, `status` (queued, running, completed, failed, skipped, evicted), `status_detail`, `error`, `updated_at` (heartbeat), `ocr_version`, `chunk_config` (hash), `model`, `chunk_count`, `completed_at`, `last_used_at` |
| `kb_chunks_<team_id>` | `kb_chunks` + `kb_embeddings` | `document_id`, `chunk_index`, `chunk_text`, `token_count`, `page_start`, `page_end`, `heading_path`, `chunk_type`, `text_hash`, `model`, `embedding` |
| `kb_pins` | `kb_pins` | `team_id`, `tag_id`, `document_id`, `pinned_at` |
| `knowledge_bases` | `knowledge_bases` | `team_id`, `name`, `description`, `system_prompt`, `scope`, `model`, `created_by`, `created_at`, `updated_at` |
| `docs.page_count`, `docs.tag_dates` | `docs.page_count`, `doc_tags.created_at` | Pages (set at upload, conversion and OCR; 1 when unknown) and when each tag was given |

- **One chunk collection per team**, with two MongoDB Search indexes: `kb_vector_index` (the team
  model's width; `document_id` as a filter field) and `kb_lexical_index` (`chunk_text`, `heading_path`;
  `document_id` as a token). A vector index has one width, so the collection is per team, not per
  deployment; a model change rebuilds the vector index and the embeddings are made again as documents
  are used (kept ones at once), as the design's decision 10.
- **Embedding reuse:** before calling the model, chunks of the team with the same `text_hash` and model
  lend their embedding (the design's replacement for doc-router's `embedding_cache`). Query embeddings
  get a small in-process LRU.

## 4. Search (design section 5)

The scope's indexed documents are found first (a `docs` query: tags any/all, cases, documents,
metadata equality and ranges, upload dates, joined to `kb_docs`), then one aggregation on the team's
chunk collection: `$rankFusion` over `$search` (lexical) and `$vectorSearch` (semantic), both filtered
to those document ids, with doc-router's query-shape weights. `$vectorSearch` is exact (`exact: true`)
when the scope's chunks are few enough for it to be fast (the design's exact scan), else approximate
with a generous `numCandidates`. Neighbours (`coalesce_neighbors`) come by `chunk_index ± n`. The
result has delta's `KbSearchResult` shape plus the scope's coverage. Without `$rankFusion` (an older
MongoDB) it falls back to vector search, as doc-router does today.

## 5. Routes (delta's, the same paths and shapes)

| Route | Who |
|---|---|
| `POST /v0/teams/{team}/knowledge/index/{document_id}` (`?force`), `GET` the same | runs.execute / documents.read |
| `GET /v0/teams/{team}/knowledge/index/{document_id}/passages` (added after the port) | documents.read |
| `POST /v0/teams/{team}/knowledge/documents`, `GET .../knowledge-bases/{kb_id}/documents` (added after the port) | documents.read |
| `POST /v0/teams/{team}/knowledge/search`, `/coverage`, `/prepare` | documents.read (prepare: runs.execute) |
| `GET /v0/teams/{team}/knowledge/kept-tags`, `POST .../kept-tags/preview`, `PUT .../kept-tags` | documents.read / team admin |
| `POST /v0/teams/{team}/knowledge/chat` | documents.read |
| `POST`, `GET` `/v0/teams/{team}/knowledge-bases`; `GET`, `PUT`, `DELETE` `.../{kb_id}` | config.write / documents.read |
| `POST .../{kb_id}/search`, `GET .../{kb_id}/coverage`, `POST .../{kb_id}/prepare`, `POST .../{kb_id}/chat` | documents.read (prepare: runs.execute) |
| `kb_config` in the team update route, and the catalog (models, presets, bounds) with the team | team admin |

## 6. Phases

1. **The index** (backend): `kb_config` and its catalog; delta's chunking; `docs.page_count`;
   `kb_docs` and the per-team chunk collection with its search indexes; `get_chunks` (claim, OCR text by
   pages, chunk, reuse and embed, swap in a transaction); the `kb_index` job; scope, search, coverage,
   prepare; the `knowledge` and `knowledge-bases` routes; chat; migration 54. The agent's search tool,
   the flows `kb_tool` node and prompts move to scopes. Old KB code removed.
2. **Kept tags and eviction**: `kb_pins`, `docs.tag_dates`, pinning where tags are given (upload,
   document and bulk tag edits), rebalancing, the kept-tags routes, the hourly eviction task.
3. **Screens**, ported from delta's frontend: the Search page (scope builder, search, save as a knowledge
   base, Ask), the knowledge bases page and dialog, the Knowledge base and Kept indexed cards in the
   team settings, a document's index status, the prompt's knowledge field, the case page's Ask tab.
   Added after the port, in both products: a document's passages (View passages) and a knowledge
   base's Documents tab (its scope's documents with their index state).
4. **Clients and docs**: the TypeScript and Python SDKs, the MCP server, `docs/knowledge_base/`,
   the website's knowledge base pages (with the release).

Each phase ends with its tests passing (the design's test list, against MongoDB).

## 7. Deviations from delta

| Area | delta | doc-router | Why |
|---|---|---|---|
| Storage | Postgres tables, row-level security | MongoDB collections, team filter in every query | The back end |
| Search | Exact SQL scan + `tsvector`, fused in SQL | MongoDB Search `$rankFusion` of `$vectorSearch` and `$search` | The back end |
| Embedding models | Two curated Bedrock models, Titan V2 by default | The same two, Titan V2 by default (decided 2026-12-20), plus OpenAI's `text-embedding-3-small` and `-large` | Some Community Edition installs use OpenAI rather than Bedrock |
| Cost | Out of scope | Embeddings are metered in SPUs, as doc-router does today | doc-router's billing |
| Connectors (`filter.source`, ImageRight sync) | Yes | No connectors: `filter.source` is not offered | Connectors are not ported |
| When a document got a tag | `doc_tags.created_at` | `docs.tag_dates.<tag>`, written where tags change (`ad.kb.kept.tags_changed`); the upload date when absent | Tags are an array on the document |
| Page counts | Counted at upload, conversion and from a connector | Counted at upload (PyMuPDF) and from the OCR; no backfill: an older document counts as 1 page until its OCR or index | As delta: no backfill |
| Case prompts | Read the case through the knowledge base's passages | Read the case's documents (doc-router's case prompts); a case prompt with a knowledge base gets its passages too | doc-router's case prompts predate this item |
| Metadata keys in a scope | Any key | No `.` or `$` (MongoDB path characters) | The back end |
| Case ids in a scope | UUIDs | Any string (a case's `case_id`) | doc-router's case ids |
| Chat model setting | On the LLM settings page | On the Knowledge base settings page (`kb_config.chat_model`) | doc-router has no team LLM settings page |
| Prompt knowledge field | Document and case prompts | Document prompts | doc-router prompts have no case target |
