"""Deployment mode: how this installation is sold and billed.

``DEPLOYMENT_MODE`` (environment):

- unset / ``default``: hosted or self-managed installs. Organizations start as ``individual`` and
  move to ``team`` / ``enterprise``; SPU usage is limited by credits and Stripe subscriptions.
- ``aws-marketplace``: the AWS Marketplace AMI (docs/aws_marketplace_ami_plan.md). The buyer pays
  AWS per instance hour, so there are no credits or plans: every organization is ``enterprise``
  (unlimited SPUs; usage is still recorded).
"""

from __future__ import annotations

import logging
import os

logger = logging.getLogger(__name__)

AWS_MARKETPLACE = "aws-marketplace"
DEFAULT = "default"
_KNOWN = (DEFAULT, AWS_MARKETPLACE)


def deployment_mode() -> str:
    mode = (os.getenv("DEPLOYMENT_MODE") or DEFAULT).strip().lower()
    if mode not in _KNOWN:
        logger.warning(f"Unknown DEPLOYMENT_MODE '{mode}', using '{DEFAULT}'")
        return DEFAULT
    return mode


def is_aws_marketplace() -> bool:
    return deployment_mode() == AWS_MARKETPLACE


def default_org_type() -> str:
    """Type of organizations created for new users and by default in the API."""
    return "enterprise" if is_aws_marketplace() else "individual"


def allowed_org_types() -> list[str]:
    return ["enterprise"] if is_aws_marketplace() else ["individual", "team", "enterprise"]


async def ensure_org_types(db) -> int:
    """In AWS Marketplace mode, make every organization ``enterprise`` (startup).

    Covers organizations created by earlier versions and databases restored from other installs.
    Returns the number of organizations changed.
    """
    if not is_aws_marketplace():
        return 0
    result = await db.organizations.update_many(
        {"type": {"$ne": "enterprise"}}, {"$set": {"type": "enterprise"}}
    )
    if result.modified_count:
        logger.info(f"AWS Marketplace mode: {result.modified_count} organization(s) set to enterprise")
    return result.modified_count
