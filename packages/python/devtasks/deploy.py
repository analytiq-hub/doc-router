"""Deployments, the AWS Marketplace AMI and Marketplace releases (project scripts).

    uv run deploy compose up [--embedded]      build the images and (re)start Docker Compose
    uv run deploy compose down                 stop the Compose stack (either variant)
    uv run deploy compose clean                stop it and remove its volumes (the database too)
    uv run deploy compose logs [--embedded]    follow the logs, with timestamps
    uv run deploy kind setup|up|down|destroy   the local Kubernetes (kind) cluster and the app in it

    uv run ami bundle|validate|build VERSION [--local]   the Marketplace AMI with Packer (seller account)
    uv run aws-marketplace STEP [VERSION] [ARGS]         deploy/ami/aws_marketplace.py (status, check,
                                                         build, upload, diff, validate, submit, restrict, release)

``compose up`` writes ``deploy/compose/.env`` from the repository's ``.env`` and the overrides in
``.env.compose`` (``.env.compose.embedded`` with ``--embedded``, which also holds the generated MongoDB
passwords, kept across deploys); a key set in both takes the override's value.
"""

from __future__ import annotations

import argparse
import hashlib
import os
import urllib.request
from pathlib import Path

from devtasks.common import AMI_DIR, COMPOSE_DIR, ROOT, fail, python, require, run, say

KIND_SCRIPTS = ROOT / "deploy" / "scripts"
COMPOSE_FILES = {False: "docker-compose.yml", True: "docker-compose.embedded.yml"}
COMPOSE_VOLUMES = ("compose_doc-router-local-mongodb", "compose_doc-router-local-mongodb-configdb")


# --- compose ---------------------------------------------------------------------------------


def _read_env(path: Path) -> dict[str, str]:
    """``KEY=value`` lines, comments and blank lines skipped (the last value of a key wins)."""
    values: dict[str, str] = {}
    for line in path.read_text().splitlines():
        stripped = line.strip()
        if not stripped or stripped.startswith("#") or "=" not in stripped:
            continue
        values[stripped.split("=", 1)[0].strip()] = stripped
    return values


def _write_compose_env(overrides: Path) -> None:
    base = ROOT / ".env"
    for path in (base, overrides):
        if not path.is_file():
            fail("deploy", f"{path.relative_to(ROOT)} is missing.")
    merged = {**_read_env(base), **_read_env(overrides)}
    target = COMPOSE_DIR / ".env"
    target.write_text("\n".join(merged.values()) + "\n")
    target.chmod(0o600)
    say("deploy", f"Wrote {target.relative_to(ROOT)} from .env and {overrides.name}")


def _compose(file: str, *args: str, check: bool = True) -> int:
    return run("deploy", ["docker", "compose", "-f", file, *args], cwd=COMPOSE_DIR, check=check)


def compose_up(embedded: bool) -> None:
    require("deploy", "docker", "Install Docker Desktop or Docker Engine.")
    run("deploy", [ROOT / "scripts" / "check-app-secret-env.sh", ".env"])
    file = COMPOSE_FILES[embedded]
    if embedded:
        overrides = ROOT / ".env.compose.embedded"
        run("deploy", [COMPOSE_DIR / "mongodb" / "generate-env.sh", overrides.name])
        _write_compose_env(overrides)
        run("deploy", [COMPOSE_DIR / "mongodb" / "check-legacy-volume.sh", f"deploy/compose/{file}", "deploy/compose/.env"])
    else:
        _write_compose_env(ROOT / ".env.compose")
    _compose(file, "--env-file", ".env", "build")
    _compose(file, "down")
    _compose(file, "--env-file", ".env", "up", "-d")


def compose_down(remove_volumes: bool) -> None:
    flags = ["down", "-v"] if remove_volumes else ["down"]
    for file in COMPOSE_FILES.values():  # whichever variant is running
        _compose(file, *flags, check=False)
    if remove_volumes:
        for volume in COMPOSE_VOLUMES:
            run("deploy", ["docker", "volume", "rm", volume], check=False)
        say("deploy", "Removed the containers and volumes.")


def deploy_main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(prog="uv run deploy", description="Deploy to Docker Compose or a local kind cluster.")
    sub = parser.add_subparsers(dest="target", required=True)
    compose = sub.add_parser("compose", help="Docker Compose (builds the images)")
    compose.add_argument("action", choices=["up", "down", "clean", "logs"])
    compose.add_argument("--embedded", action="store_true", help="with MongoDB in the stack (docker-compose.embedded.yml)")
    kind = sub.add_parser("kind", help="the local Kubernetes (kind) cluster")
    kind.add_argument("action", choices=["setup", "up", "down", "destroy"],
                      help="setup: create the cluster; up: deploy the app; down: uninstall it; destroy: delete the cluster")
    args = parser.parse_args(argv)

    if args.target == "compose":
        if args.action == "up":
            compose_up(args.embedded)
        elif args.action == "down":
            compose_down(remove_volumes=False)
        elif args.action == "clean":
            compose_down(remove_volumes=True)
        else:
            raise SystemExit(_compose(COMPOSE_FILES[args.embedded], "logs", "-f", "--timestamps", check=False))
    else:
        script = {"setup": "setup-kind.sh", "up": "deploy-kind.sh", "down": "down-kind.sh", "destroy": "destroy-kind.sh"}
        run("deploy", [KIND_SCRIPTS / script[args.action]])


# --- the AMI ---------------------------------------------------------------------------------

RELEASES = "https://github.com/analytiq-hub/doc-router/releases/download"
DEFAULT_VARS = ROOT.parent / "analytiq-terraform" / "applications" / "marketplace" / "ami.pkrvars.hcl"
DEFAULT_PROFILE = "analytiq-marketplace-admin"


def _bundle(version: str, local: bool) -> Path:
    dist = AMI_DIR / "dist"
    dist.mkdir(exist_ok=True)
    name = f"docrouter-ami-bundle-{version}.tar.gz"
    bundle = dist / name
    if local:
        run("ami", [AMI_DIR / "build-bundle.sh", version, dist])
        return bundle
    for file in (name, f"{name}.sha256"):
        url = f"{RELEASES}/{version}/{file}"
        say("ami", f"Downloading {url}")
        try:
            urllib.request.urlretrieve(url, dist / file)
        except Exception as e:
            fail("ami", f"Cannot download {url}: {e}")
    expected = (dist / f"{name}.sha256").read_text().split()[0]
    actual = hashlib.sha256(bundle.read_bytes()).hexdigest()
    if actual != expected:
        fail("ami", f"{name}: SHA-256 {actual} does not match the release's {expected}")
    say("ami", f"{name}: SHA-256 checked")
    return bundle


def ami_main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(
        prog="uv run ami",
        description="Build the AWS Marketplace AMI with Packer (deploy/ami/README.md). "
        "Needs packer and `aws sso login --profile <profile>`.",
    )
    parser.add_argument("action", choices=["bundle", "validate", "build"],
                        help="bundle: fetch the release bundle; validate: also packer validate; build: also packer build")
    parser.add_argument("version", help="the release, vX.Y.Z")
    parser.add_argument("--local", action="store_true", help="bundle this checkout instead of the GitHub release (testing)")
    parser.add_argument("--vars", type=Path, default=Path(os.environ.get("AMI_VARS", DEFAULT_VARS)),
                        help=f"the Packer variables file (default: {DEFAULT_VARS})")
    parser.add_argument("--profile", default=os.environ.get("AMI_AWS_PROFILE", DEFAULT_PROFILE),
                        help=f"the seller account's AWS CLI profile (default: {DEFAULT_PROFILE})")
    args = parser.parse_args(argv)

    bundle = _bundle(args.version, args.local)
    if args.action == "bundle":
        return
    require("ami", "packer", "Install Packer (https://developer.hashicorp.com/packer).")
    packer_vars = ["-var", f"version={args.version}", "-var", f"bundle={bundle}", f"-var-file={args.vars}"]
    run("ami", ["packer", "init", "."], cwd=AMI_DIR)
    run("ami", ["packer", "validate", *packer_vars, "."], cwd=AMI_DIR)
    if args.action == "build":
        run("ami", ["packer", "build", *packer_vars, "."], cwd=AMI_DIR, env={"AWS_PROFILE": args.profile})


def aws_marketplace_main(argv: list[str] | None = None) -> None:
    """Pass everything to deploy/ami/aws_marketplace.py, which has its own --help."""
    import sys

    args = list(sys.argv[1:] if argv is None else argv)
    env = {"AMI_AWS_PROFILE": os.environ.get("AMI_AWS_PROFILE", DEFAULT_PROFILE)}
    raise SystemExit(run("aws-marketplace", [python(), AMI_DIR / "aws_marketplace.py", *args], env=env, check=False))
