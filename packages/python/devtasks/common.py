"""Shared helpers for the developer commands: paths, running a step, failing with a message."""

from __future__ import annotations

import os
import shlex
import shutil
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
PYTHON_DIR = ROOT / "packages" / "python"
TS_DIR = ROOT / "packages" / "typescript"
FRONTEND = TS_DIR / "frontend"
SDK_TS = TS_DIR / "sdk"
MCP = TS_DIR / "mcp"
TESTS_UI = ROOT / "tests-ui"
COMPOSE_DIR = ROOT / "deploy" / "compose"
AMI_DIR = ROOT / "deploy" / "ami"


def say(prefix: str, message: str) -> None:
    print(f"[{prefix}] {message}", flush=True)


def fail(prefix: str, message: str, code: int = 1) -> None:
    print(f"[{prefix}] {message}", file=sys.stderr, flush=True)
    sys.exit(code)


def require(prefix: str, tool: str, hint: str) -> str:
    path = shutil.which(tool)
    if not path:
        fail(prefix, f"{tool} not found on PATH. {hint}")
    return path


def run(prefix: str, args: list[str], *, cwd: Path = ROOT, env: dict | None = None, check: bool = True) -> int:
    """Run one step, showing it; a failing step stops the command with its exit code."""
    shown = shlex.join(str(a) for a in args)
    where = "" if cwd == ROOT else f" (in {cwd.relative_to(ROOT)})"
    say(prefix, f"$ {shown}{where}")
    result = subprocess.run([str(a) for a in args], cwd=cwd, env={**os.environ, **(env or {})})
    if check and result.returncode != 0:
        sys.exit(result.returncode)
    return result.returncode


def python() -> str:
    """The interpreter running this command: the project environment that `uv run` synced."""
    return sys.executable
