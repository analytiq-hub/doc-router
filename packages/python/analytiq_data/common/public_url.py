"""PUBLIC_URL: the public address of this DocRouter site (formerly NEXTAUTH_URL).

Used for the cross-origin check on browser requests, the session cookie's ``Secure`` flag, OAuth
callback addresses, links in emails and Stripe redirects.

- ``PUBLIC_URL`` set: used as is (trailing slash removed).
- Only the obsolete ``NEXTAUTH_URL`` set: an error (it was renamed; set ``PUBLIC_URL`` instead).
- Neither set: ``http://localhost:5173`` (the Vite dev server) in development and tests
  (``ENV`` ``dev``, ``test`` or ``pytest*``); an error in production.

The API server and the worker call :func:`check_public_url` at startup and refuse to start on an
error.
"""

from __future__ import annotations

import logging
import os

logger = logging.getLogger(__name__)

DEV_PUBLIC_URL = "http://localhost:5173"


class PublicUrlError(RuntimeError):
    """PUBLIC_URL is missing, or only the obsolete NEXTAUTH_URL is set."""


def _is_dev_env() -> bool:
    env = (os.getenv("ENV") or "dev").strip().lower()
    return env in ("dev", "test") or env.startswith("pytest")


def public_url() -> str:
    """The site's public URL without a trailing slash; raises :class:`PublicUrlError`."""
    url = (os.getenv("PUBLIC_URL") or "").strip().rstrip("/")
    if url:
        return url
    legacy = (os.getenv("NEXTAUTH_URL") or "").strip().rstrip("/")
    if legacy:
        raise PublicUrlError(
            "NEXTAUTH_URL is obsolete: it was renamed PUBLIC_URL. "
            f"Set PUBLIC_URL={legacy} instead of NEXTAUTH_URL (in .env, the compose or Helm "
            "configuration, or /etc/docrouter/override.env on the AWS Marketplace AMI)."
        )
    if _is_dev_env():
        return DEV_PUBLIC_URL
    raise PublicUrlError(
        "PUBLIC_URL is not set. Set it to the public address of this DocRouter site, for example "
        "PUBLIC_URL=https://docs.example.com (NEXTAUTH_URL, its old name, is no longer read)."
    )


def configured_public_url() -> str | None:
    """PUBLIC_URL as configured (no development default), or None. For decisions that must not
    rely on a default, such as the session cookie's ``Secure`` flag."""
    url = (os.getenv("PUBLIC_URL") or "").strip().rstrip("/")
    return url or None


def check_public_url() -> str:
    """Startup check: returns the public URL or raises :class:`PublicUrlError` (logged)."""
    try:
        url = public_url()
    except PublicUrlError as e:
        logger.error(f"Startup failed: {e}")
        raise
    if os.getenv("PUBLIC_URL") and os.getenv("NEXTAUTH_URL"):
        logger.warning("NEXTAUTH_URL is obsolete and ignored (PUBLIC_URL is set); remove it")
    logger.info(f"PUBLIC_URL: {url}")
    return url
