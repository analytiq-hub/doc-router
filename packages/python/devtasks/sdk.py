"""The Python SDK (packages/python/sdk): test, build, publish (project script).

    uv run sdk test [PYTEST ARGS]     its tests
    uv run sdk build                  the wheel and sdist in packages/python/sdk/dist/
    uv run sdk publish [--test]       build, upload to PyPI (TestPyPI with --test), then install the
                                      published package in a fresh virtualenv and run the smoke test

Uploads use twine (through uvx) and its credentials in ~/.pypirc:

    [pypi]
     username = __token__
     password = <pypi-token>
    [testpypi]
     username = __token__
     password = <testpypi-token>
"""

from __future__ import annotations

import argparse
import shutil
import tempfile
from pathlib import Path

from devtasks.common import PYTHON_DIR, python, require, run, say

SDK = PYTHON_DIR / "sdk"


def _build() -> list[Path]:
    dist = SDK / "dist"
    shutil.rmtree(dist, ignore_errors=True)
    run("sdk", ["uv", "build", "--out-dir", dist], cwd=SDK)
    return sorted([*dist.glob("*.whl"), *dist.glob("*.tar.gz")])  # not the .gitignore uv writes there


def _smoke_test(test_index: bool) -> None:
    """Install the package just published into a throwaway virtualenv and run tests/smoke_test.py."""
    with tempfile.TemporaryDirectory(prefix="docrouter-sdk-smoke-") as tmp:
        venv = Path(tmp) / "venv"
        run("sdk", ["uv", "venv", venv])
        index = (["--index-url", "https://test.pypi.org/simple/", "--extra-index-url", "https://pypi.org/simple/"]
                 if test_index else [])
        run("sdk", ["uv", "pip", "install", "--python", venv / "bin" / "python", "--no-cache", "--reinstall",
                    *index, "docrouter-sdk"])
        run("sdk", [venv / "bin" / "python", SDK / "tests" / "smoke_test.py"])


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(prog="uv run sdk", description="The Python SDK: test, build, publish.")
    sub = parser.add_subparsers(dest="action", required=True)
    sub.add_parser("test", help="run its tests (extra arguments go to pytest)")
    sub.add_parser("build", help="build the wheel and sdist")
    publish = sub.add_parser("publish", help="build, upload, install from the index and smoke-test")
    publish.add_argument("--test", action="store_true", help="TestPyPI instead of PyPI")
    args, extra = parser.parse_known_args(argv)

    require("sdk", "uv", "Install uv (https://docs.astral.sh/uv/).")
    if args.action == "test":
        raise SystemExit(run("sdk", [python(), "-m", "pytest", "tests/", "-v", *extra], cwd=SDK, check=False))
    files = _build()
    say("sdk", "Built " + ", ".join(f.name for f in files))
    if args.action == "publish":
        repository = ["--repository", "testpypi"] if args.test else []
        run("sdk", ["uvx", "twine", "upload", *repository, *files])
        _smoke_test(args.test)
        say("sdk", f"Published to {'TestPyPI' if args.test else 'PyPI'} and smoke-tested.")
