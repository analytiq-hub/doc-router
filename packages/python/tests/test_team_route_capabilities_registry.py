"""Registry of team routes and required capabilities (phase 3 regression guard)."""

import re
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[3]
ROUTES_DIR = REPO_ROOT / "packages" / "python" / "app" / "routes"

ALLOWED_TEAM_DEPS = {
    "require_team_documents_read",
    "require_team_documents_write",
    "require_team_runs_execute",
    "require_team_config_read",
    "require_team_config_write",
    "require_team_admin_capability",
    "get_team_admin_user",
    "get_team_user",  # membership-only (e.g. permissions/me, team API tokens)
    "get_admin_user",  # platform sysadmin-only team routes (e.g. team LLM test chat)
    "get_team_billing_read_user",  # team.admin or platform sysadmin (billing read)
}

DEP_PATTERN = re.compile(
    r"Depends\((require_team_[a-z_]+|get_team_user|get_team_admin_user|get_team_billing_read_user|get_admin_user)\)"
)

TEAM_ROUTE_PATTERN = re.compile(
    r"@\w+_router\.(get|post|put|delete|patch)\([^)]*/v0/teams/\{team_id\}"
)

FORBIDDEN_TEAM_AUTH = ("get_admin_or_team_user",)


def test_team_routes_declare_capability_dependencies():
    """Team-scoped handlers must not use bare get_team_user except where listed."""
    violations: list[str] = []
    for path in sorted(ROUTES_DIR.glob("*.py")):
        text = path.read_text()
        if "/v0/teams/" not in text and "team_id" not in text:
            continue
        for i, line in enumerate(text.splitlines(), start=1):
            if "Depends(get_team_user)" in line and path.name not in {
                "team_permissions.py",
                "token.py",
            }:
                violations.append(f"{path.name}:{i}: {line.strip()}")
            m = DEP_PATTERN.search(line)
            if m and m.group(1) not in ALLOWED_TEAM_DEPS:
                violations.append(f"{path.name}:{i}: unknown dep {m.group(1)}")
            for forbidden in FORBIDDEN_TEAM_AUTH:
                if forbidden in line and TEAM_ROUTE_PATTERN.search(
                    "\n".join(text.splitlines()[max(0, i - 5) : i])
                ):
                    violations.append(f"{path.name}:{i}: {forbidden} on team route")
    assert not violations, "Team routes missing capability deps:\n" + "\n".join(violations)


def test_team_scoped_handlers_use_capability_dependency():
    """Each /v0/teams/{team_id} handler should declare a capability dep on the signature."""
    violations: list[str] = []
    for path in sorted(ROUTES_DIR.glob("*.py")):
        lines = path.read_text().splitlines()
        for i, line in enumerate(lines):
            if not TEAM_ROUTE_PATTERN.search(line):
                continue
            window = "\n".join(lines[i : min(i + 25, len(lines))])
            if "async def" not in window:
                continue
            if not DEP_PATTERN.search(window):
                violations.append(f"{path.name}:{i + 1}: team route handler missing capability Depends")
    assert not violations, "Team handlers without capability deps:\n" + "\n".join(violations)
