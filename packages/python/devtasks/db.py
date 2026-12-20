"""Database shortcuts (a project script: ``uv run db ...``).

    uv run db backup dev                   write the database's data to backups/dev-<time>/
    uv run db restore dev DUMP             replace the database's data with a dump (asks first)

``dev`` is this machine's database: ``MONGODB_URI`` and the database named by ``ENV`` (default
``dev``) in the repository's ``.env``, the database the backend and worker use. ``backup`` only
reads it. ``restore`` refuses a database on another machine and a running backend, names what it
replaces and asks you to type ``dev``; it then offers to back up what it replaces
(``backups/dev-<time>-before-restore/``). ``--yes`` skips both questions (and the backup).

A dump is a folder with ``manifest.json`` and, per collection, its documents as gzipped BSON
(``<name>.bson.gz``, as mongodump writes them) and its options and indexes
(``<name>.metadata.json``). Document files are in GridFS, so they are in the dump. Not in it:
``migration_lock``, and the MongoDB Search indexes (mongot), which are rebuilt afterwards.

After loading, ``restore`` runs the migrations (``packages/python/migrate.py``): they bring an older
dump up to this checkout's schema and recreate the search indexes. A dump newer than the checkout is
refused, since the migrations would revert it.

Dumps are real data: ``backups/`` is git-ignored.
"""

from __future__ import annotations

import argparse
import gzip
import json
import os
import shutil
import socket
import struct
import subprocess
import sys
from datetime import UTC, datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
PYTHON_DIR = ROOT / "packages" / "python"
BACKUPS = ROOT / "backups"  # git-ignored: a dump is real data

FORMAT = 1
SKIPPED = {"migration_lock"}  # a lock held when the dump was taken would block the next migration
LOCAL_HOSTS = {"localhost", "127.0.0.1", "::1"}
BATCH_BYTES = 16 * 1024 * 1024
BATCH_DOCS = 1000


def _say(message: str) -> None:
    print(f"[db] {message}", flush=True)


def _fail(message: str) -> None:
    sys.exit(f"[db] {message}")


# --- the dev database ------------------------------------------------------------------------


class Target:
    """The database a context names: its URI (shown without the password) and database name."""

    def __init__(self, environment: str) -> None:
        try:
            from dotenv import dotenv_values
            from pymongo.uri_parser import parse_uri
        except ImportError as e:
            _fail(f"{e.name} is not installed in .venv; run `uv run init` first.")
        values = dotenv_values(ROOT / ".env")
        self.environment = environment
        self.uri = os.environ.get("MONGODB_URI") or values.get("MONGODB_URI") or "mongodb://localhost:27017"
        self.dbname = os.environ.get("ENV") or values.get("ENV") or "dev"
        parsed = parse_uri(self.uri)
        self.hosts = [f"{h}:{p}" for h, p in parsed["nodelist"]] or ["(srv)"]
        self.local = not self.uri.startswith("mongodb+srv://") and all(
            h in LOCAL_HOSTS for h, _ in parsed["nodelist"]
        )

    def describe(self) -> str:
        return f"{self.environment} database '{self.dbname}' at {', '.join(self.hosts)}"

    def connect(self):
        from pymongo import MongoClient

        client = MongoClient(self.uri, serverSelectionTimeoutMS=5000)
        try:
            client.admin.command("ping")
        except Exception as e:
            _fail(f"Cannot connect to the {self.describe()}: {e}")
        return client


def _ask(question: str) -> str:
    """The answer, lowercased; end of input or Ctrl-C cancels with nothing changed."""
    try:
        return input(f"[db] {question}").strip().lower()
    except (EOFError, KeyboardInterrupt):
        print()
        _fail("Cancelled; the database was not changed.")


def _backend_running() -> int | None:
    port = int(os.environ.get("FASTAPI_PORT") or 8000)
    with socket.socket() as s:
        s.settimeout(0.5)
        return port if s.connect_ex(("127.0.0.1", port)) == 0 else None


def _code_schema_version() -> int:
    """The schema version this checkout migrates to (the number of migrations)."""
    sys.path.insert(0, str(PYTHON_DIR))
    from analytiq_data.migrations.migration import MIGRATIONS

    return len(MIGRATIONS)


def _git_commit() -> str | None:
    try:
        return subprocess.run(
            ["git", "rev-parse", "--short", "HEAD"], cwd=ROOT, capture_output=True, text=True, check=True
        ).stdout.strip()
    except Exception:
        return None


# --- the dump format -------------------------------------------------------------------------


class DumpError(Exception):
    pass


def read_manifest(folder: Path) -> dict:
    path = folder / "manifest.json"
    if not path.is_file():
        raise DumpError(f"{folder} is not a dump (no manifest.json).")
    manifest = json.loads(path.read_text())
    if manifest.get("format") != FORMAT:
        raise DumpError(f"{folder} has dump format {manifest.get('format')}; this checkout reads {FORMAT}.")
    for name in manifest["collections"]:
        if not (folder / f"{name}.bson.gz").is_file() or not (folder / f"{name}.metadata.json").is_file():
            raise DumpError(f"{folder} is incomplete: the files of '{name}' are missing.")
    return manifest


def _raw_documents(path: Path):
    """The BSON documents of a ``.bson.gz`` file, as raw bytes (each starts with its int32 length)."""
    with gzip.open(path, "rb") as f:
        while header := f.read(4):
            if len(header) < 4:
                raise DumpError(f"{path.name} is truncated.")
            (size,) = struct.unpack("<i", header)
            body = f.read(size - 4)
            if len(body) != size - 4:
                raise DumpError(f"{path.name} is truncated.")
            yield header + body


def write_dump(client, target: Target, folder: Path) -> dict:
    from bson import json_util
    from bson.codec_options import CodecOptions
    from bson.raw_bson import RawBSONDocument

    db = client[target.dbname]
    raw = CodecOptions(document_class=RawBSONDocument)
    version = db.migrations.find_one({"_id": "schema_version"})
    folder.mkdir(parents=True)
    collections: dict[str, dict] = {}
    for info in sorted(db.list_collections(), key=lambda c: c["name"]):
        name = info["name"]
        if name.startswith("system.") or name in SKIPPED:
            continue
        kind = info.get("type", "collection")
        metadata = {
            "name": name,
            "type": kind,
            "options": info.get("options", {}),
            "indexes": list(db[name].list_indexes()) if kind == "collection" else [],
        }
        (folder / f"{name}.metadata.json").write_text(
            json_util.dumps(metadata, json_options=json_util.CANONICAL_JSON_OPTIONS, indent=1)
        )
        count = 0
        with gzip.open(folder / f"{name}.bson.gz", "wb", compresslevel=1) as out:
            if kind == "collection":
                for doc in db.get_collection(name, codec_options=raw).find({}, batch_size=BATCH_DOCS):
                    out.write(doc.raw)
                    count += 1
        collections[name] = {"type": kind, "documents": count}
    manifest = {
        "format": FORMAT,
        "environment": target.environment,
        "database": target.dbname,
        "created_at": datetime.now(UTC).isoformat(timespec="seconds"),
        "git_commit": _git_commit(),
        "schema_version": version.get("version") if version else None,
        "collections": collections,
    }
    (folder / "manifest.json").write_text(json.dumps(manifest, indent=1) + "\n")
    return manifest


def _index_models(indexes: list[dict]):
    from pymongo import IndexModel

    models = []
    for spec in indexes:
        spec = dict(spec)
        if spec.get("name") == "_id_":
            continue
        key = list(spec.pop("key").items())
        if any(field == "_fts" for field, _ in key):  # a text index lists its fields in weights
            key = [(f, v) for f, v in key if f not in ("_fts", "_ftsx")]
            key = [(field, "text") for field in spec.get("weights", {})] + key
        for internal in ("v", "ns", "textIndexVersion"):
            spec.pop(internal, None)
        models.append(IndexModel(key, **spec))
    return models


def load_dump(client, target: Target, folder: Path, manifest: dict) -> int:
    """Drop every collection of the database, then create and fill the dump's. Returns the documents."""
    from bson import json_util
    from bson.raw_bson import RawBSONDocument

    db = client[target.dbname]
    for name in db.list_collection_names():
        if not name.startswith("system."):
            db.drop_collection(name)
    total = 0
    entries = manifest["collections"]
    views = [n for n, e in entries.items() if e["type"] == "view"]
    for name in [n for n in entries if n not in views] + views:  # a view may name a collection
        metadata = json_util.loads((folder / f"{name}.metadata.json").read_text())
        db.create_collection(name, **metadata["options"])
        if metadata["type"] != "collection":
            continue
        collection = db[name]
        batch: list = []
        size = 0
        for raw in _raw_documents(folder / f"{name}.bson.gz"):
            batch.append(RawBSONDocument(raw))
            size += len(raw)
            if size >= BATCH_BYTES or len(batch) >= BATCH_DOCS:
                collection.insert_many(batch, ordered=True)
                total += len(batch)
                batch, size = [], 0
        if batch:
            collection.insert_many(batch, ordered=True)
            total += len(batch)
        models = _index_models(metadata["indexes"])
        if models:
            collection.create_indexes(models)
    return total


# --- commands --------------------------------------------------------------------------------


def _new_folder(environment: str, suffix: str = "") -> Path:
    stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
    return BACKUPS / f"{environment}-{stamp}{suffix}"


def _backup(target: Target, folder: Path) -> Path:
    _say(f"Backing up the {target.describe()}")
    client = target.connect()
    try:
        manifest = write_dump(client, target, folder)
    except BaseException as e:
        shutil.rmtree(folder, ignore_errors=True)  # no half-written dump left to be restored
        if isinstance(e, KeyboardInterrupt):
            _fail("Interrupted; nothing was kept.")
        _fail(f"Backup failed, nothing was kept: {e}")
    finally:
        client.close()
    documents = sum(c["documents"] for c in manifest["collections"].values())
    size = sum(f.stat().st_size for f in folder.iterdir()) / 2**20
    _say(
        f"Backed up {len(manifest['collections'])} collections, {documents} documents "
        f"(schema version {manifest['schema_version']}, {size:.0f} MB) to {folder.relative_to(ROOT)}"
    )
    return folder


def backup(args: argparse.Namespace) -> None:
    _backup(Target(args.environment), _new_folder(args.environment))


def restore(args: argparse.Namespace) -> None:
    folder = Path(args.dump).expanduser()
    if not folder.is_absolute():
        folder = (Path.cwd() / folder) if (Path.cwd() / folder).exists() else ROOT / folder
    try:
        manifest = read_manifest(folder)
    except DumpError as e:
        _fail(str(e))
    if not args.yes and not sys.stdin.isatty():
        _fail("Not a terminal: cannot ask for confirmation (use --yes).")
    target = Target(args.environment)
    if not target.local:
        _fail(f"The {target.describe()} is not on this machine; restore only replaces a local database.")
    if port := _backend_running():
        _fail(f"A backend is running on port {port}; stop it (and the worker) first.")
    wanted, head = manifest["schema_version"], _code_schema_version()
    if wanted is not None and wanted > head:
        _fail(f"The dump is at schema version {wanted}; this checkout only knows {head}. Update the checkout.")

    if not args.yes:
        _say(
            f"This replaces ALL data in the {target.describe()} with the {manifest['environment']} "
            f"dump {folder.name} (database '{manifest['database']}', schema version {wanted})."
        )
        if _ask(f"Type '{target.environment}' to continue: ") != target.environment:
            _fail("Cancelled; the database was not changed.")
        if _ask(f"Back up the current {target.environment} data first? [y/N] ") in ("y", "yes"):
            _backup(target, _new_folder(target.environment, "-before-restore"))
        else:
            _say("Not backing up first.")

    _say(f"Loading {folder.name} into the {target.describe()}")
    client = target.connect()
    try:
        documents = load_dump(client, target, folder, manifest)
    except BaseException as e:
        _fail(f"Restore failed; the {target.environment} database is incomplete, restore again: {e}")
    finally:
        client.close()
    _say(f"Loaded {len(manifest['collections'])} collections, {documents} documents. Running the migrations")
    env = {**os.environ, "MONGODB_URI": target.uri, "ENV": target.dbname}
    result = subprocess.run([sys.executable, str(PYTHON_DIR / "migrate.py")], cwd=PYTHON_DIR, env=env)
    if result.returncode != 0:
        _fail("The data is restored, but the migrations failed (see above); run them again before starting.")
    _say(f"Restored; the {target.environment} database is at schema version {head}.")


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(
        prog="uv run db", description="Back up and restore this machine's database."
    )
    commands = parser.add_subparsers(dest="command", required=True)

    backup_parser = commands.add_parser(
        "backup", help="write the database's data to backups/<context>-<time>/ (read only)"
    )
    backup_parser.add_argument("environment", choices=["dev"])
    backup_parser.set_defaults(func=backup)

    restore_parser = commands.add_parser(
        "restore", help="replace the database's data with a dump (asks to confirm)"
    )
    restore_parser.add_argument("environment", choices=["dev"])
    restore_parser.add_argument("dump", help="a dump folder, such as backups/dev-20261220-101500")
    restore_parser.add_argument(
        "--yes", action="store_true", help="do not ask for confirmation or offer a backup"
    )
    restore_parser.set_defaults(func=restore)

    args = parser.parse_args(argv)
    args.func(args)


if __name__ == "__main__":
    main()
