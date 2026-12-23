# Blob storage: documents and OCR in S3 or on a local disk

Roadmap item 3. Revised 2026-12-22 after reading doc-router-delta's blob store
(`../doc-router-delta/docs/design/blob-stores.md`, `analytiq_data/blobstore/`). The first version of
this plan (filesystem and MinIO backends with a metadata collection, GridFS kept as a backend) is
replaced.

Document files, OCR output and flow files move out of MongoDB GridFS into a blob store: the install's
S3 bucket (`AWS_S3_BUCKET_NAME`), or a local disk (`LOCAL_BLOB_ROOT`). Both use delta's key layout.
`uv run blobstore migrate` copies an install's existing GridFS files to the store; `uv run blobstore
purge`, run separately, deletes them from GridFS. After that, MongoDB holds no file bytes. The same
commands move an install from one backend to the other (`--from local`, `--from s3`).

## Decisions (2026-12-22)

- **Two backends, one per install:** S3 (the default) or a local disk, as delta's `S3BlobStore` and
  `LocalBlobStore`. GridFS is not kept as a backend. Not ported: Azure, GCS, MinIO.
- **S3 uses one bucket per install: `AWS_S3_BUCKET_NAME`, from the environment only.** Today a
  sysadmin can change the bucket on the System > AWS page (`cloud_config.s3_bucket_name`, seeded from
  the environment at first start, and the stored value wins). That setting is removed: changing it
  would make every stored document unreadable.
- **Delta's key layout, team first** (below), the same on both backends. Every blob call names the
  team.
- **Existing files are moved by commands, not a background task.** `uv run blobstore migrate`
  copies each file from a source to a target, both named and required (`--from gridfs|local|s3
  --to local|s3`), and checks it; it never deletes anything. Deleting from the source is a separate
  command, `uv run blobstore purge`, run when the operator chooses.
- **Textract reads each PDF where it is stored** on S3. On a local disk it uploads a scratch copy to
  `AWS_S3_BUCKET_NAME`, as today, when the install has one; otherwise Textract is not offered.
- **No store identity check** (delta records `s3://<bucket>/<prefix>` at first start and refuses a
  changed one). Nothing in the database depends on which store holds the files, so switching stores
  is: copy, change the settings, start. The cost: a mistyped bucket, root or `ENV` starts the app
  against an empty store, with documents showing as missing, so the settings are checked at setup
  (below), not recorded.
- **Not ported from delta:** plugin call files (`calls/…`), connector PDF caches, Postgres
  transactions (MongoDB equivalents are named where needed).

## Choosing the backend

```
BLOB_BACKEND=s3|local          # unset: s3 when AWS_S3_BUCKET_NAME is set; otherwise the app refuses to start
AWS_S3_BUCKET_NAME=…           # s3
AWS_S3_SSE=…                   # s3: encryption of every write (empty: the bucket's default)
LOCAL_BLOB_ROOT=/data/blobs    # local
```

| Install | Backend |
|---|---|
| AWS Marketplace AMI (CloudFormation creates the bucket) | `s3` |
| Kubernetes (Helm) | `s3`; `local` only with a `ReadWriteMany` volume |
| Docker Compose on one host | either; `local` with a volume on the host's disk |
| On-prem without S3 | `local` |
| Development | `s3` with a shared dev bucket (keys under `dev/`), or `local` |

The backend is chosen at setup. Moving an install to another store is `migrate --from … --to …`
(below), then changing the settings. At startup the app logs the store it uses
(`s3://<bucket>/<env>/` or `local:<root>/<env>/`), and the setup check (System > AWS, and a new
check for a local root) says whether it can be read and written.

## Key layout

Every key starts with the environment, then the team. On S3 a key is the object key; on a local disk
it is a path under `LOCAL_BLOB_ROOT`.

```
<bucket or LOCAL_BLOB_ROOT>/
├── <env>/teams/<team_id>/docs/<doc_id>/<file_name>          files: original upload, PDF rendition
├── <env>/teams/<team_id>/docs/<doc_id>/ocr/json              ocr: <doc_id>_json
├── <env>/teams/<team_id>/docs/<doc_id>/ocr/text              ocr: <doc_id>_text
├── <env>/teams/<team_id>/docs/<doc_id>/ocr/text_page_<n>     ocr: <doc_id>_text_page_<n>
├── <env>/teams/<team_id>/flows/<execution_id>/…              flow_blobs: <execution_id>/…
├── <env>/teams/<team_id>/flows/pins/<flow_revid>/…           flow_pins: pin/<flow_revid>/…
└── textract/tmp/<date>/<uuid>                                 S3 only: Textract scratch (see below)
```

- **`<env>`** is `ENV`, written as a key segment: lowercase, `_` turned into `-`, and checked
  against delta's rule (`^[a-z][a-z0-9-]{0,31}$`) at startup. The Marketplace AMI pins `ENV=prod`
  (`deploy/ami/files/firstboot.sh`), so its keys start with `prod/`. The prefix lets dev and test
  share a bucket or a disk; each Marketplace stack has its own bucket.
- **Deleting a team, a document or a flow run is one prefix delete.** The store refuses any key
  outside `<env>/` before any I/O, and a prefix delete must end with `/`.
- **The keys stored in MongoDB don't change.** `docs.mongo_file_name`, `docs.pdf_file_name`, the OCR
  key names and every `BinaryRef.storage_id` (`flow_blobs:<key>`, `flow_pins:<key>`) in `run_data`
  and `pin_data` stay as they are. The store maps `(team, bucket, key)` to its key, so no stored
  document is rewritten.
- **`ad.flows.delete_flow_executions` keeps working** (resume handover, `inherited_file_runs`): a
  run's prefix becomes `<env>/teams/<team>/flows/<execution_id>/`.
- `textract/tmp/` stays outside `<env>/`, so the bucket's lifecycle rule for it never reaches stored
  files.

## The store

New package `analytiq_data/blobstore/`, after delta's:

- **The store moves bytes only,** as delta's does. **The interface:** `put` (returns size and
  SHA-256), `get`, `stat`, `sha256`, `get_range`, `open_stream`, `delete`, `delete_prefix`,
  `iter_keys`, `describe`, and `native_location(key)`: `(bucket, key)` on S3, `None` on a local
  disk.
- **What is known of a file is its row in the `blobs` collection** (below), as delta's `blobs`
  table: not S3 user metadata or side files.
- **Key helpers**, shared by both backends: `doc_key(team_id, doc_id, name)`,
  `ocr_key(team_id, doc_id, part)`, `flow_key(team_id, key)`, `pin_key(team_id, flow_revid, …)`,
  `team_prefix`, `flow_prefix`.
- **`S3BlobStore(bucket, env)`:** encryption from `ad.aws.s3_encryption_kwargs()` (`AWS_S3_SSE`,
  `AWS_S3_SSE_KMS_KEY_ID`); the AWS session and credentials in `analytiq_data/aws/aws_client.py`; the
  bucket's region from `HeadBucket`, as today. Uploads carry `ChecksumSHA256`, so S3 checks the bytes
  on arrival and `sha256(key)` reads the checksum back without downloading.
- **`LocalBlobStore(root, env)`**, ported from delta's `local.py`:
  - A key with an empty, `.` or `..` part, a backslash or a colon, or that resolves outside the root,
    is refused.
  - A write goes to a temporary file in the same folder, is flushed, then renamed into place, so a
    reader never sees half a file. File I/O runs in threads.
  - A delete removes the file or folder, then the folders left empty, up to `<root>/<env>/`.
  - Every process that reads or writes files (the backend, the workers) must see the same root: one
    host's disk under Compose, an NFS or SMB share, or a Kubernetes `ReadWriteMany` volume.
  - Use XFS (or ext4 with enough inodes) for a large corpus: a document has up to N+2 OCR files.
- **Downloads** keep going through the app's routes, as today, on both backends. Signed URLs (S3
  presigned URLs, delta's app-signed links for a local disk, `links.py`) come with the first feature
  that needs them, such as the PDF viewer's range requests (roadmap item 14).

`analytiq_data/mongodb/blob.py` stops being the blob API. It is kept only for the migration, which
reads GridFS. The callers (`common/file.py`, `ocr/ocr.py`, `flows/engine.py`, `flows/items.py`,
`flows/triggers/enqueue.py`, `flows/run_files.py`, `app/routes/flows.py`, `worker/worker.py`, about 20
sites) move to the store and pass the team: every one of them already has it in scope (the document,
the execution or the flow).

### The `blobs` collection

One row per stored file (`analytiq_data/blobstore/registry.py`), as delta's `blobs` table:

```
{ _id: <store key>, team_id, bucket: "files"|"ocr"|"flow_blobs"|"flow_pins", key: <GridFS key>,
  content_type, size, sha256, metadata: {…}, state: "pending"|"stored"|"deleting",
  pending: {…}, created_at, updated_at }
```

- **`metadata`** is the dict GridFS kept with the file (`type`, `user_file_name`, `n_pages`,
  `ocr_type`, `ocr_config_fingerprint`, a flow file's name and type), so callers get the same shape
  back (`load_blob` returns `{"blob", "metadata", "upload_date"}`), and what queried GridFS's
  `.files` collections (`ocr/bulk_analyze.py`) queries `blobs` instead.
- **`size` and `sha256`** are what `migrate` and `purge` check copies against.
- Indexes: `(bucket, key)` unique, `team_id`, `pending.at`, `(state, updated_at)`
  ([indexes.md](indexes.md)).

**It is also the outbox.** MongoDB and the store can't be written in one transaction:

- **A write** (`save_blob`) records what it is about to write in `pending` (a new file's row is
  created in state `pending`), writes to the store, then moves `pending` into the row (state
  `stored`). A replaced file's row keeps describing the stored version until the write is confirmed.
- **A delete** (`delete_blob`, `delete_blob_prefix`) marks the rows `deleting`, deletes the files,
  then the rows.
- **The sweeper** (`sweep`), in the worker's hourly cleanup (where `delete_flow_executions` already
  runs), handles what is older than 15 minutes: a `pending` write whose bytes are in the store (same
  SHA-256) is completed; one whose bytes are not is dropped, and a never-stored row goes with its
  file; a `deleting` row's file is deleted again, then the row.

## Textract

- **On S3:** Textract reads the document's PDF in place (`S3Object` from `native_location`), so the
  upload to `textract/tmp/` and the delete after it go away for stored files. This is what delta
  does. A flow's PDF is a flow file, also in S3 and read in place.
- **On a local disk:** `native_location` is `None`, so Textract gets a scratch copy in
  `AWS_S3_BUCKET_NAME` under `textract/tmp/`, deleted after the job, as today. Delta hides Textract on
  a non-S3 store instead; keeping the scratch copy lets an on-prem install with AWS credentials still
  use Textract.
- **On a local disk without a bucket:** Textract is not offered. The OCR engine list hides it, a new
  team's default OCR is the PDF's text, and a run that asks for Textract fails saying why.
- The setup check (`aws/setup_check.py`) also tests a read and a delete under `<env>/` on S3.

## Moving files: `uv run blobstore`

A versioned migration can't copy a large corpus: it blocks startup. And a background task would run
unattended on every install. Instead, an operator runs commands, in two separate steps: copy, then
(when satisfied) delete from the source.

```
uv run blobstore migrate --from gridfs|local|s3 --to local|s3
                         [--from-root PATH] [--from-bucket NAME] [--to-root PATH] [--to-bucket NAME]
                         [--dry-run] [--bucket files|ocr|flow_blobs|flow_pins] [--concurrency 4]
uv run blobstore status  [--from …]
uv run blobstore purge   [--from gridfs|local|s3] [--from-root PATH] [--from-bucket NAME]
                         [--dry-run] [--orphans] [--yes]
```

- **`migrate` takes both ends, and both are required:** `--from gridfs|local|s3` and
  `--to local|s3`. Nothing is inferred from `BLOB_BACKEND`, so the command says in full what it copies
  where. A local disk's path is `--from-root` / `--to-root` (default `LOCAL_BLOB_ROOT`), a bucket is
  `--from-bucket` / `--to-bucket` (default `AWS_S3_BUCKET_NAME`). The two ends must be different
  stores (different backends, or two local roots, or two buckets); the command prints both
  identities (`s3://<bucket>/<env>/`, `local:<root>/<env>/`) before it starts.
- All three read `MONGODB_URI`, `ENV` and the backend's settings from `.env`, as `uv run db` does
  (`packages/python/devtasks/db.py`), or from the process environment, which wins. In a container
  without the repository (Compose, the Marketplace AMI, Kubernetes), the same code runs as
  `python -m analytiq_data.blobstore.cli <command>` inside the backend image, which sees the same
  `LOCAL_BLOB_ROOT` volume as the app.
- **The `blobs` rows are the record:** `migrate` writes them, and checks against them. Running a
  command again skips what is already copied and verified, so each can be stopped and restarted at
  any point.

### `migrate --from gridfs --to local|s3`: GridFS to the store

`--to` should be the store the app is configured with, since the app already writes new files there;
the command says so when it differs.

- **For each key** in the four GridFS buckets (its newest version, if an interrupted save left two):
  1. Find its team: `files` through `docs` (`mongo_file_name` or `pdf_file_name`); `ocr` through the
     document id in the key; `flow_blobs` through `flow_executions`; `flow_pins` through
     `flow_revisions` and `flows`.
  2. Skip it when its `blobs` row is already `stored`: copied by an earlier run, or written by the
     app since the upgrade (newer than the GridFS copy).
  3. Write it to its key (`save_blob`), with a row carrying the GridFS file's metadata, size and
     SHA-256.
  4. Read the SHA-256 back from the store and compare it with the GridFS file's.
- **GridFS is not touched.** No file is deleted and no collection dropped. A file written to GridFS
  after a run (by an older release still running somewhere) is copied by the next run.
- **A file no row refers to** (an orphan, such as a document's file left by a failed delete) has no
  team, so no key. It is listed and not copied.
- **A mismatch** is retried, then reported, and its row removed. The command exits non-zero while
  any file is uncopied, saying how many and why.
- **`--dry-run`** lists what would be copied, by bucket, with counts, bytes and orphans.
- **The app does not read GridFS** (the fallback was removed on 2026-12-23, see Built): a file not
  yet copied cannot be opened, so `migrate` runs right after the upgrade. `migrate` and `purge` read
  GridFS themselves (`analytiq_data/mongodb/blob.py` stays for them).

### `migrate --from local|s3 --to s3|local`: from one store to another

The layout is the same on both backends, so no team lookup is needed: every file with a `blobs` row
is copied to the same key in the target, and the rows don't change. The same works between two buckets or two local
roots, to move an install's files without changing backend. `textract/tmp/` is not copied.

- **For each `blobs` row** of the environment: skip it when the target already holds the file with
  the row's SHA-256; otherwise copy it (streamed) and check the target's SHA-256 against the row's. A
  mismatch is retried, then reported.
- **A file in the source without a row** (an orphan) is listed and not copied.
- **The source is not touched,** so the app keeps running on it while the copy runs.
- **Switching over:**
  1. Run `migrate --from <old> --to <new>`, while the app keeps running on the old store, as often as
     needed. Each run copies only what is new.
  2. Stop the app and the workers, so no file is written during the last pass.
  3. Run `migrate --from <old> --to <new>` once more. It copies what was written since the last run
     and exits zero only when every row's file is in the target and verified; with any file left, it
     says which. Don't go on until it exits zero.
  4. Change `.env` (or the Compose file, or the Helm values) to the new backend, and start the app.
     Rows still `pending` or `deleting` carry over: their keys are the same in the new store.
- **Downtime** is steps 2 to 4: the last pass copies only what was written since the previous run.
- **`--dry-run`** lists what would be copied, with counts and bytes, and checks that both stores can
  be reached.

### `status`

Per source: files in it, copied, not copied (with why), orphans (GridFS only), and whether the
source has been purged.

### `purge`: delete from the source, separately

- **Deletes only what is verified in the target.** For each source file, it needs a `stored` row
  and checks the target's copy again against the row's SHA-256 (`sha256(key)`: S3's stored checksum,
  or the file hashed on a local disk), deleting the source file only when they match. A file with no
  row, or whose copy is missing or different, is left and reported.
- **Not the store in use:** it refuses a source that is the store the app is configured with
  (`BLOB_BACKEND` and its settings), so run it after the settings point at the new store.
- **Orphans** are left unless `--orphans` is given, after the list from `migrate` has been checked.
- **The store in use** can be purged only with `--orphans`, and then only of files no `blobs` row
  refers to (in any state), older than an hour, such as an interrupted setup check's test file: a
  write records its row before it uploads, so such a file is never being written.
- **Asks first:** it prints what it will delete (counts and bytes per bucket) and asks y/N, unless
  `--yes` (for scripts); without a terminal to answer it cancels. `--dry-run` only prints. It suggests `uv run db backup` first when it
  finds no recent backup in `backups/`.
- **GridFS:** when all four buckets are empty, it drops their `.files` and `.chunks` collections and
  records that GridFS is gone (`blobstore_state`): the app then stops reading GridFS. This is the step
  that shrinks MongoDB.
- **A local disk:** files are deleted, then the empty folders up to `<root>/<env>/`. **S3:** objects
  under `<env>/` are deleted; the bucket itself is left.
- Like `migrate`, it can be stopped and run again.

### Upgrading an install

The release notes and `INSTALL.*` say to choose the backend (S3 unless there is no bucket), run
`migrate` after upgrading, and `purge` once the install has run on the store for a while. For the
Marketplace AMI, `deploy/ami/README.md` gives the `docker compose exec` lines. Until `migrate` runs,
files from earlier releases cannot be opened; until `purge` runs, MongoDB stays large.

## Backups

After the cutover, `uv run db backup` holds the database without the files, and a restore needs the
files too:

- **S3:** document turning on S3 versioning for the bucket (or AWS Backup). The CloudFormation stack
  already keeps the bucket when the stack is deleted (`Retain`).
- **Local disk:** back up `LOCAL_BLOB_ROOT` with the database: file system snapshots, or an
  incremental copy (rsync). A full copy of a large corpus is impractical.
- `uv run db restore` warns when the dump predates the cutover.

## Deployment

- **Compose:** with `local`, one volume (a bind mount of the host's disk, or a named volume) mounted
  at `LOCAL_BLOB_ROOT` in both the backend and the queue worker. With `s3`, nothing new.
- **Helm:** `storage.backend: s3|local`. With `local`, a `ReadWriteMany` PVC (NFS, EFS, CephFS,
  Longhorn) mounted in the backend pods; the chart refuses `local` without a storage class that
  supports it, since `replicaCount.backend` is 2 and workers run inside the backend pods.
- **Marketplace AMI:** `s3` only (the stack's bucket); nothing changes in the template beyond the IAM
  policy below.
- **IAM for `s3`:** `s3:GetObject`, `PutObject`, `DeleteObject` and `ListBucket` on `<env>/*`, plus
  the existing `textract/tmp/*`.

## Tests

As delta's (`tests/conftest.py`, `test_blobstore_contract.py`):

- **Isolation (autouse):** clear `AWS_*` credentials, `AWS_S3_*`, `BLOB_*`, `LOCAL_BLOB_ROOT` and
  `ENV` overrides from the developer's shell and `.env`, and set dummy credentials. A test run can
  never reach the real bucket or disk.
- **moto:** a new dev dependency. Our S3 client is async (aiobotocore), which moto's in-process mock
  does not intercept reliably, so tests use `ThreadedMotoServer` and point the store at it. That needs
  an internal `S3_ENDPOINT_URL` setting for tests; it is not offered to users.
- **Every API test runs on moto by default,** through the same fixture, so the roughly 2,000 tests
  that upload documents need no change. An `api_local` fixture runs the app on a local store under
  `tmp_path`, for a set of tests that cover uploads, OCR, flow files, deletes and the migration.
- **Contract tests, run on both backends:** put, get, replace, missing keys, ranges, streaming,
  prefix delete, keys outside `<env>/` refused. Local only: paths outside the root refused, atomic
  writes, empty folders removed.
- **`migrate --from gridfs --to local|s3` tests:** `--from` and `--to` both required; a GridFS corpus copied with teams resolved
  and GridFS left unchanged; a run stopped in the middle and run again copies nothing twice; a file
  added to GridFS later is copied by the next run; a mismatch is not recorded and exits non-zero;
  orphans listed and not copied; `--dry-run` changes nothing; a file not yet copied is not read
  by the app.
- **`migrate --from local|s3 --to s3|local` tests:** the same store at both ends refused; local to S3, S3 to local and bucket to bucket, every file under `<env>/` copied
  to the same key, `textract/tmp/` skipped; a rerun copies only new files; the last pass exits non-zero
  while any file is unverified; the app then starts on the new store with every document readable.
- **`purge` tests:** deletes only files recorded and verified in the target; leaves a file whose copy
  is missing or different; refuses the store the app is configured with;
  leaves orphans unless `--orphans`; asks before deleting unless `--yes`; drops the GridFS
  collections only when all four buckets are empty; removes empty folders on a local disk.
- **Textract on a local disk:** the scratch copy is made and deleted; without a bucket, Textract is
  hidden and a run asking for it fails with the reason.
- **`blobs` rows and the sweeper:** a write records its row and replaces a file whole; a failed
  write leaves a `pending` row the sweeper drops (with the file of a never-stored row); a failed
  replacement keeps the stored version; a write interrupted after the upload is completed by the
  sweeper; a failed delete is retried; the sweeper leaves other environments' rows.

## Built

**Phase 1 (2026-12-23):** `analytiq_data/blobstore/` (`base.py`, `s3.py`, `local.py`,
`registry.py`, `factory.py`, `check.py`), not used by the app yet.

- **The store moves bytes only;** each file's row is in `blobs` (above), with the metadata GridFS
  kept, its size and SHA-256, and the outbox states. `save_blob`, `load_blob`, `find_blob`,
  `delete_blob`, `delete_blob_prefix` and `sweep` work on the rows and the store together.
- `store_key(team, bucket, key, doc_id)` maps today's GridFS keys to the layout above.
- **S3 clients** are opened per operation through `ad.aws.get_aws_client_for(…, "s3")`.
- **Startup** logs `Blob store: s3://<bucket>/<env>/` (or `local:…`, or "not configured").
- **Setup check:** System > AWS gains a "Bucket blob store" step (write, read, delete under
  `<env>/setup-check/`) when the backend is `s3`. The local root's check comes with phase 2.
- **Tests:** an autouse fixture clears the blob store and AWS settings (dummy credentials, empty
  AWS config files); a moto server (`moto[server]`, a dev dependency) backs the S3 store (moto keeps
  no `ChecksumSHA256`, so the tests exercise `sha256`'s download fallback); the contract tests and
  the row tests run on both backends (`tests/test_blobstore.py`). The tests' `ENV` without xdist is
  now `pytest_<8 hex>`, short enough for the key prefix.

**Phase 2 (2026-12-23): the cutover.** The app keeps files in the store.

- **`analytiq_data/blobstore/files.py`** is what the app calls: `write_blob`, `read_blob`,
  `remove_blob`, `remove_blobs_by_prefix`, `find_metadata`. Files are still named by their GridFS
  bucket and key. A write needs the file's team (and a document file its document): callers pass it
  where they have it (an upload, OCR, flow nodes, trigger items, pinned files), else
  `resolve_owner` finds it from the key (the document, the execution, or the flow of the
  revision). Reads and deletes find the file by its `blobs` row.
- **GridFS fallback** (removed 2026-12-23, below): a file with no row was read from GridFS; deletes
  removed the GridFS copy too.
  A file in both is read from the store.
- **Callers moved:** `common/file.py`, `ocr/ocr.py`, the flow engine's file writes, trigger items,
  flow item reads, run-file and pinned-file deletes, the flow routes, and what queried GridFS's
  `ocr.files` directly (`ocr/bulk_analyze.py`, the knowledge base's OCR checks). A knowledge base
  document's OCR version is now the OCR file's SHA-256 (the GridFS file id for files not yet moved),
  so documents indexed before are re-indexed once.
- **Startup:** the app and the worker refuse to start without a store (`require_store`); a local
  root is checked at startup (write, read, delete). The worker's hourly cleanup runs the sweeper.
- **The bucket is the environment's:** `get_s3_bucket_name` reads only `AWS_S3_BUCKET_NAME`;
  System > AWS shows it read-only; the API ignores a bucket sent by older clients; startup no
  longer copies it into `cloud_config`; migration 55 (`RemoveStoredS3BucketName`) removes the
  stored value, logging one that differed from the environment's.
- **Tests:** every test's app writes to a per-process bucket on the moto server; the TypeScript
  SDK and MCP tests' backend uses a local store in a temporary folder.
- Not changed: `migrations/migration.py`'s old migrations; the notebooks' `upload_file_async`
  (files no document owns stay in GridFS); Textract's scratch copy (phase 3).

**Phase 3 (2026-12-23): Textract.**

- **In place on S3:** `run_textract` takes `s3_location`, the `(bucket, key)` of the same PDF in
  the S3 store (`ad.blobstore.native_location("files", pdf_file_name)`), and points Textract at it:
  no scratch copy is uploaded to `textract/tmp/` or deleted, and no S3 client is opened. The OCR
  job and the knowledge base's OCR pass it through `run_document_ocr(pdf_location=…)`.
  `docrouter_flows/services.run_ocr`, unused since the flows OCR node moved to OCR an item's PDF
  bytes (2026-06-17), was deleted.
- **A scratch copy otherwise,** as before: a PDF on a local disk, one not yet moved out of GridFS,
  and a flow item's PDF bytes (`run_flow_ocr_on_pdf`). Only the scratch copy is ever deleted.
- **No bucket** (a local disk with no `AWS_S3_BUCKET_NAME`): the OCR catalog marks Textract
  unavailable (`textract_enabled`, greyed out in the team's OCR settings), saving it is refused, a
  team that never chose an engine gets the PDF's text (`pymupdf`), and a run that asks for Textract
  fails saying it needs a bucket.
- Textract reads the stored object with the app's credentials, as it read the scratch copy: the
  role needs `s3:GetObject` on `<env>/*` (and `kms:Decrypt` for a KMS-encrypted bucket), which the
  blob store already needs.

**Phase 4 (2026-12-23): the commands and the deployment.**

- **`uv run blobstore migrate|status|purge`** (`devtasks/blobstore.py`, which loads `.env`, then
  `analytiq_data/blobstore/cli.py`; in a container `python -m analytiq_data.blobstore.cli`), on
  `analytiq_data/blobstore/migrate.py`:
  - `migrate --from gridfs --to s3|local`: each key's newest GridFS file is copied with a `blobs`
    row carrying its metadata, its team found by `resolve_owner`, and its GridFS date (the OCR date
    users see); the copy's SHA-256 is checked; a key that already has a row (copied before, or
    written by the app since) is skipped; orphans are listed. A copy that does not verify is
    removed and reported, and the command exits 1.
  - `migrate --from local|s3 --to s3|local`: every `blobs` row's file is copied to the same key,
    checked against the row on both sides; files without a row are listed. Both stores must be for
    the same `ENV`; the same store at both ends is refused.
  - `purge --from gridfs`: deletes the GridFS files whose copy in the store in use matches their
    row (`--orphans`: also files nothing owns), asks first (y/N, unless `--yes`), and once all four buckets are
    empty drops their collections and records it.
    `purge --from local|s3` deletes an old store's files verified in the store in use; on the store
    in use it needs `--orphans` and deletes only files no row refers to, older than an hour.
  - `status`: per GridFS bucket, files copied, left and orphans; or a store's files with rows,
    verified in the store in use, and orphans.
  - `uv run blobstore purge` says when `backups/` has no backup from the last day.
- **Compose:** the backend and the worker get `BLOB_BACKEND`, `LOCAL_BLOB_ROOT=/data/blobs` and
  `AWS_S3_SSE_KMS_KEY_ID`, and mount `${LOCAL_BLOB_PATH:-doc-router-blobs}` at `/data/blobs` (used
  with `BLOB_BACKEND=local`).
- **Helm:** `storage.backend: s3|local`; `local` creates a `ReadWriteMany` claim
  (`storage.local.storageClass`, kept on uninstall) or uses `storage.local.existingClaim`, mounted
  in the backend pods; the chart refuses `local` without either. `config.s3SseKmsKeyId` added.
- **Docs:** `deploy/README.md` (where files are kept, upgrading from GridFS),
  `deploy/ami/README.md` and a draft section in `deploy/ami/release-notes.md` (the `docker compose
  exec` lines), `INSTALL.*`, `.env.example.*`.
- Not done: the website's pages (with the release), `on_prem_installation_architecture.md`.

**The GridFS fallback removed (2026-12-23),** after the dev and production installs were moved
(phase 5, done early): `read_blob`, `remove_blob`, `remove_blobs_by_prefix` and `find_metadata`
use only the store and the `blobs` rows; the knowledge base's OCR version is the OCR file's SHA-256
only; deleting a flow no longer sweeps GridFS pins; `common/file.py`'s GridFS-only helpers
(`upload_file_async`, `download_all_files_async`) are gone. An install upgrading from a release
that kept files in GridFS must run `uv run blobstore migrate --from gridfs` right after the
upgrade: until then those files cannot be opened. The `--from gridfs` commands stay.

## Phases

1. **The store, unused:** `analytiq_data/blobstore/` with both backends, key helpers, the `blobs`
   collection with its outbox states and sweeper, the `ENV` check, the startup log of the store and
   the setup check, test isolation and moto, contract tests on both backends.
2. **Cutover:** callers move to the store with the team; writes go to the store; reads fall back to
   GridFS; the sweeper in the worker's cleanup; `ocr/bulk_analyze.py` on `blobs`; the bucket setting removed from System > AWS and the API (a
   migration unsets `cloud_config.s3_bucket_name`).
3. **Textract:** in place on S3; the scratch copy, or Textract hidden, on a local disk.
4. **`uv run blobstore migrate|status|purge`,** with `--from` and `--to` (both required), the
   Compose and Helm wiring for `local`, and the upgrade instructions.
5. **Done 2026-12-23:** the GridFS fallback removed. `analytiq_data/mongodb/blob.py` stays, for
   `blobstore migrate|status|purge --from gridfs`.

Phases 1 to 4 ship in one release.

## Also to update

- [flow_ocr_cache_plan.md](flow_ocr_cache_plan.md): store its cache under
  `<env>/teams/<team>/docs/<doc_id>/…` instead of a new GridFS bucket.
- [on_prem_installation_architecture.md](on_prem_installation_architecture.md): document files are in
  S3 or on the install's disk; Textract on a local disk needs a bucket for its scratch copies.
- `INSTALL.*`, `deploy/README.md`, `.env.example.*` and the Helm values: `BLOB_BACKEND`,
  `LOCAL_BLOB_ROOT`, and the IAM policy for `s3`.
- The website (`../docrouter.github.io`): where documents are stored, in the install and security
  pages. The release notes: choosing the backend, running `uv run blobstore migrate` after upgrading
  and `purge` later, moving between backends, backups.

## Open questions

- **An S3-compatible store (MinIO)?** The S3 store could take an endpoint URL, but Textract can't read
  from one; with the local backend available, it isn't needed now.
