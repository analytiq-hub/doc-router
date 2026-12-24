"""Developer commands: setup, the local stack, tests and builds (project scripts, `uv run <command>`).

    uv run init [--ui] [--kind]            first-time setup (uv run has already synced Python)
    uv run dev                             FastAPI + worker + Vite, with migrations (start-all.sh)
    uv run tests [PYTEST ARGS]             the Python tests, without the slow KB ones
    uv run tests ci|kb|flow|scale|all      a set of Python tests (extra arguments go to pytest)
    uv run tests ts|vitest                 the TypeScript SDK and MCP tests | the frontend's Vitest
    uv run tests ui [--debug]              the Puppeteer UI tests (needs the app on BASE_URL, default :5173)
    uv run tests ami                       the AMI scripts on Docker (no AWS)
    uv run tests aws-cfn AMI [--region R] [--kms]   the CloudFormation template in the test account
    uv run build vite                      typecheck and build the Vite SPA (dist-vite/)
    uv run build images [frontend|backend] [--tag T] [--push]   the container images

`uv run` installs the Python dependencies (uv.lock) into .venv before every command, so there is no
separate Python setup step; `init` adds what uv does not install: the TypeScript packages, and the
CPython WASI build the flows Code node runs user code in.
"""

from __future__ import annotations

import argparse
import os
import shutil
import sys

from devtasks.common import (
    AMI_DIR,
    FRONTEND,
    MCP,
    PYTHON_DIR,
    ROOT,
    SDK_TS,
    TESTS_UI,
    fail,
    python,
    require,
    run,
    say,
)

NPM_HINT = "Install Node.js 24 (https://nodejs.org)."


# --- init ------------------------------------------------------------------------------------


def ensure_code_runtime() -> None:
    """The flows Code node's CPython WASI build (pinned, checked; a no-op when cached)."""
    run("init", [python(), "-m", "analytiq_data.flows.code_runner.python_wasi"], cwd=PYTHON_DIR)


def install_typescript() -> None:
    require("init", "npm", NPM_HINT)
    run("init", ["npm", "install"], cwd=SDK_TS)
    run("init", ["npm", "run", "build"], cwd=SDK_TS)
    # --no-save links the in-repo SDK even when its version is not published to npm yet.
    run("init", ["npm", "install", "--no-save", "../sdk"], cwd=MCP)
    run("init", ["npm", "run", "build"], cwd=MCP)
    run("init", ["npm", "install"], cwd=FRONTEND)


def install_ui_tests() -> None:
    require("init", "npm", NPM_HINT)
    run("init", ["npm", "install"], cwd=TESTS_UI)
    run("init", ["npx", "puppeteer", "browsers", "install", "chrome"], cwd=TESTS_UI)


def init_main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(
        prog="uv run init",
        description="First-time setup: the TypeScript packages and the flows Code node runtime "
        "(uv run installs the Python dependencies itself).",
    )
    parser.add_argument("--ui", action="store_true", help="also set up the Puppeteer UI tests")
    parser.add_argument("--kind", action="store_true", help="also create the local Kubernetes (kind) cluster")
    parser.add_argument("--no-typescript", action="store_true", help="skip the TypeScript packages")
    args = parser.parse_args(argv)
    ensure_code_runtime()
    if not args.no_typescript:
        install_typescript()
    if args.ui:
        install_ui_tests()
    if args.kind:
        run("init", [ROOT / "deploy" / "scripts" / "setup-kind.sh"])
    say("init", "Done. Start the app with `uv run dev`.")


# --- dev -------------------------------------------------------------------------------------


def dev_main(argv: list[str] | None = None) -> None:
    argparse.ArgumentParser(
        prog="uv run dev",
        description="Start the local stack: migrations, FastAPI, the worker and Vite (start-all.sh). "
        "Ctrl+C stops it.",
    ).parse_args(argv)
    env_file = ROOT / ".env"
    if not env_file.is_file():
        fail("dev", "No .env at the repository root; copy .env.example.local and fill it in.")
    shutil.copyfile(env_file, FRONTEND / ".env.local")
    run("dev", [ROOT / "scripts" / "sync-branding.sh"])
    os.chdir(ROOT)
    os.execv(str(ROOT / "start-all.sh"), [str(ROOT / "start-all.sh")])


# --- tests -----------------------------------------------------------------------------------

PYTEST_SETS = {
    "python": (["-n", "auto", "-m", "not kb_slow"], "the Python tests, without the slow KB ones (default)"),
    "ci": (["-n", "auto", "-m", "ci and not word and not kb_slow"], "the CI sample (marked ci, no Word cases; ~1 min)"),
    "kb": (["-v", "-m", "kb_slow"], "the slow KB tests (real search indexes)"),
    "flow": (["-q", "packages/python/tests/flows/"], "the flow engine tests"),
    "scale": (["packages/python/tests_scale"], "the scale tests"),
}


def _pytest(name: str, extra: list[str]) -> int:
    ensure_code_runtime()
    return run("tests", [python(), "-m", "pytest", *PYTEST_SETS[name][0], *extra], check=False)


def _tests_ts() -> int:
    require("tests", "npm", NPM_HINT)
    run("tests", ["npm", "install"], cwd=SDK_TS)
    run("tests", ["npm", "run", "test:all"], cwd=SDK_TS)
    run("tests", ["npm", "install", "--no-save", "../sdk"], cwd=MCP)
    return run("tests", ["npm", "test"], cwd=MCP, check=False)


def _tests_ui(debug: bool) -> int:
    install_ui_tests()
    env = {"BASE_URL": os.environ.get("BASE_URL", "http://localhost:5173")}
    return run("tests", ["npm", "run", "test:ui:debug" if debug else "test:ui"], cwd=TESTS_UI, env=env, check=False)


def _tests_aws_cfn(ami: str, region: str, kms: bool) -> int:
    script = AMI_DIR / "test" / "cfn-test.sh"
    up = [script, "up", ami, region] + (["--kms"] if kms else [])
    status = 1
    try:
        status = run("tests", up, check=False)
        if status == 0:
            status = run("tests", [script, "check"], check=False)
        if status == 0:
            status = run("tests", [script, "update"], check=False)
    finally:  # always, also after a failure or Ctrl-C, so nothing is left running
        if (AMI_DIR / "dist" / "cfn-test" / "state").exists():
            down = run("tests", [script, "down"], check=False)
            status = status or down
    return status


def tests_main(argv: list[str] | None = None) -> None:
    sets = "\n".join(f"  {name:<8} {help_}" for name, (_, help_) in PYTEST_SETS.items())
    parser = argparse.ArgumentParser(
        prog="uv run tests",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        description="Run a set of tests. Python sets pass extra arguments to pytest "
        "(uv run tests -k webhooks, uv run tests ci -x).",
        epilog=f"Python sets:\n{sets}\n  all      python, kb and scale\n\n"
        "Other sets:\n  ts       the TypeScript SDK and MCP tests\n  vitest   the frontend's Vitest tests\n"
        "  ui       the Puppeteer UI tests [--debug]\n  ami      the AMI scripts on Docker (no AWS)\n"
        "  aws-cfn  the CloudFormation template in the test account: aws-cfn AMI [--region R] [--kms]",
    )
    parser.add_argument("set", nargs="?", default="python")
    argv = list(sys.argv[1:] if argv is None else argv)
    if argv in (["-h"], ["--help"]):
        parser.print_help()
        return
    # The first argument names the set unless it is a pytest option (`uv run tests -k webhooks`).
    if argv and not argv[0].startswith("-"):
        name, extra = argv[0], argv[1:]
    else:
        name, extra = "python", argv

    if name in PYTEST_SETS:
        status = _pytest(name, extra)
    elif name == "all":
        status = max(_pytest(n, extra) for n in ("python", "kb", "scale"))
    elif name == "ts":
        status = _tests_ts()
    elif name == "vitest":
        run("tests", ["npm", "install"], cwd=FRONTEND)
        status = run("tests", ["npm", "test", "--", *extra], cwd=FRONTEND, check=False)
    elif name == "ui":
        status = _tests_ui("--debug" in extra)
    elif name == "ami":
        for script in ("check-nginx-sync.sh", "local-test.sh", "install-test.sh"):
            run("tests", [AMI_DIR / "test" / script])
        status = 0
    elif name == "aws-cfn":
        cfn = argparse.ArgumentParser(prog="uv run tests aws-cfn")
        cfn.add_argument("ami", help="the AMI ID, ami-...")
        cfn.add_argument("--region", default="us-east-1")
        cfn.add_argument("--kms", action="store_true", help="with a KMS key for the bucket and the disk")
        c = cfn.parse_args(extra)
        status = _tests_aws_cfn(c.ami, c.region, c.kms)
    else:
        parser.error(f"unknown test set: {name}")
    raise SystemExit(status)


# --- build -----------------------------------------------------------------------------------

DOCKERFILE = ROOT / "deploy" / "shared" / "docker" / "Dockerfile"


def _build_images(which: str, registry: str, tag: str, public_api_url: str, push: bool) -> None:
    require("build", "docker", "Install Docker Desktop or Docker Engine.")
    targets = {
        "frontend": ("doc-router-frontend", ["--target", "runner", "--build-arg", f"PUBLIC_API_URL={public_api_url}",
                                             "--build-arg", "NODE_ENV=production"]),
        "backend": ("doc-router-backend", ["--target", "backend"]),
    }
    for name in (["frontend", "backend"] if which == "all" else [which]):
        image, extra = targets[name]
        ref = f"{registry}/{image}:{tag}"
        run("build", ["docker", "build", "-t", ref, *extra, "-f", DOCKERFILE, "."])
        if push:
            run("build", ["docker", "push", ref])
    say("build", f"Images {'built and pushed' if push else 'built'}: {which}, tag {tag}")


def build_main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(prog="uv run build", description="Build the frontend or the container images.")
    sub = parser.add_subparsers(dest="what", required=True)
    sub.add_parser("vite", help="typecheck and production-build the Vite SPA (dist-vite/)")
    images = sub.add_parser("images", help="build the container images (deploy/shared/docker/Dockerfile)")
    images.add_argument("which", nargs="?", choices=["all", "frontend", "backend"], default="all")
    images.add_argument("--registry", default=os.environ.get("REGISTRY", "ghcr.io/analytiq-hub"))
    images.add_argument("--tag", default=os.environ.get("IMAGE_TAG", "latest"))
    images.add_argument("--public-api-url", default=os.environ.get("PUBLIC_API_URL", "http://localhost:8000"),
                        help="baked into the frontend at build time")
    images.add_argument("--push", action="store_true", help="push the images after building them")
    args = parser.parse_args(argv)
    if args.what == "vite":
        require("build", "npm", NPM_HINT)
        run("build", ["npm", "run", "typecheck"], cwd=FRONTEND)
        run("build", ["npm", "run", "build"], cwd=FRONTEND)
    else:
        _build_images(args.which, args.registry, args.tag, args.public_api_url, args.push)
