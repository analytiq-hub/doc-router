"""Backend password rules (Phase 0 S9, docs/aws_marketplace_ami_plan.md).

The frontend asks for at least 8 characters; the API enforced nothing. These rules apply to every
endpoint that sets a password: registration, admin user creation, password change and reset, and
accepting an invitation. bcrypt only uses the first 72 bytes of a password and silently ignores the
rest, so longer passwords are refused instead of being truncated without the user knowing.
"""

from __future__ import annotations

from fastapi import HTTPException

MIN_PASSWORD_LENGTH = 8
MAX_PASSWORD_BYTES = 72


def password_problem(password: str) -> str | None:
    """Why ``password`` is not acceptable, or None."""
    if len(password) < MIN_PASSWORD_LENGTH:
        return f"The password must be at least {MIN_PASSWORD_LENGTH} characters long"
    if len(password.encode("utf-8")) > MAX_PASSWORD_BYTES:
        return f"The password must be at most {MAX_PASSWORD_BYTES} bytes long"
    return None


def validate_password(password: str) -> None:
    """Raise 400 when ``password`` breaks the rules."""
    problem = password_problem(password)
    if problem:
        raise HTTPException(status_code=400, detail=problem)
