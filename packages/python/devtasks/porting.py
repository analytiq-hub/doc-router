"""Port integration nodes and credential kinds from the upstream workflow tool (project script).

    uv run flow-port node-dump [--upstream PATH] [--subdirs DIRS]   tools/flow_node_dump.jsonl
    uv run flow-port node-port                                      DocRouter packages from the dump
    uv run flow-port credential-dump [--upstream PATH]              tools/credential_dump.jsonl
    uv run flow-port credential-port [ARGS]                         schemas/credential-kinds/*.json

The dumps need a sibling checkout of the upstream repository with a built
``packages/nodes-base/dist`` (``pnpm install && pnpm build``); default ``../n8n``, or
``UPSTREAM_NODES_ROOT``.
"""

from __future__ import annotations

import argparse
import os
import sys
import tempfile
from pathlib import Path

from devtasks.common import PYTHON_DIR, ROOT, python, require, run

TOOLS = ROOT / "tools"
DEFAULT_UPSTREAM = Path(os.environ.get("UPSTREAM_NODES_ROOT", ROOT.parent / "n8n"))


def _dump(script: str, args: list[str], output: Path, env: dict | None = None) -> None:
    """Run a node dump script into a temporary file, then replace the output (no half-written dump)."""
    require("flow-port", "node", "Install Node.js 24 (https://nodejs.org).")
    import subprocess

    with tempfile.NamedTemporaryFile("wb", delete=False, dir=TOOLS, suffix=".tmp") as tmp:
        result = subprocess.run(
            ["node", "--disable-warning=DEP0040", str(TOOLS / script), *args],
            cwd=ROOT, stdout=tmp, env={**os.environ, **(env or {})},
        )
    if result.returncode:
        Path(tmp.name).unlink(missing_ok=True)
        sys.exit(result.returncode)
    Path(tmp.name).replace(output)
    print(f"[flow-port] Wrote {output.relative_to(ROOT)}", flush=True)


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(prog="uv run flow-port", description=__doc__.split("\n\n")[0])
    sub = parser.add_subparsers(dest="action", required=True)
    nd = sub.add_parser("node-dump", help="dump the upstream integration nodes to tools/flow_node_dump.jsonl")
    nd.add_argument("--upstream", type=Path, default=DEFAULT_UPSTREAM)
    nd.add_argument("--subdirs", default=os.environ.get("FLOW_DUMP_SUBDIRS", "packages/nodes-base/dist/nodes"))
    sub.add_parser("node-port", help="emit DocRouter packages from tools/flow_node_dump.jsonl")
    cd = sub.add_parser("credential-dump", help="dump the credential classes to tools/credential_dump.jsonl")
    cd.add_argument("--upstream", type=Path, default=DEFAULT_UPSTREAM)
    sub.add_parser("credential-port", help="generate schemas/credential-kinds/*.json (extra arguments: port_credentials.py's)")
    args, extra = parser.parse_known_args(argv)

    TOOLS.mkdir(exist_ok=True)
    if args.action == "node-dump":
        _dump("dump_nodes.js", ["--upstream-root", str(args.upstream)], TOOLS / "flow_node_dump.jsonl",
              env={"FLOW_DUMP_SUBDIRS": args.subdirs})
    elif args.action == "node-port":
        run("flow-port", [python(), TOOLS / "port_nodes.py", TOOLS / "flow_node_dump.jsonl", "--validate", *extra])
    elif args.action == "credential-dump":
        _dump("dump_credentials.js", ["--n8n-nodes-base", str(args.upstream / "packages" / "nodes-base")],
              TOOLS / "credential_dump.jsonl")
    else:
        run("flow-port", [python(), TOOLS / "port_credentials.py", TOOLS / "credential_dump.jsonl",
                          "--out", ROOT / "schemas" / "credential-kinds", *extra],
            env={"PYTHONPATH": str(PYTHON_DIR)})
