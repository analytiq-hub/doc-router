"""Outbound HTTP guard for flows (HTTP Request node, credential requests).

A thin wrapper over :mod:`analytiq_data.net_guard`, kept for its call sites: it raises
``RuntimeError("<purpose>: <reason>")`` as before. The rules are net_guard's: every address a host
resolves to must be public (no loopback, private, link-local, carrier-grade NAT, NAT64-embedded
internal, multicast, reserved), unless allowed by ``OUTBOUND_ALLOW_HOSTS``; a name that does not
resolve is refused (it used to be let through unchecked); no credentials in the URL.

This is the early, readable check. The connection itself must go through
``net_guard.GuardedTransport``, which checks again and connects to the checked address, so DNS
rebinding between this check and the connection cannot reach an internal address.
"""

from __future__ import annotations

from analytiq_data import net_guard

__all__ = ["validate_http_url_allowed", "validate_http_url_allowed_async"]


def validate_http_url_allowed(url: str, *, purpose: str = "HTTP Request") -> None:
    """Blocking variant (synchronous DNS). Raises ``RuntimeError`` when the URL is refused."""
    try:
        checked = net_guard.check_url(url, allow_http=True)
        net_guard.resolve_checked_sync(checked)
    except net_guard.UrlRefused as e:
        raise RuntimeError(f"{purpose}: {e}") from None


async def validate_http_url_allowed_async(url: str, *, purpose: str = "HTTP Request") -> None:
    """Non-blocking variant. Raises ``RuntimeError`` when the URL is refused."""
    try:
        await net_guard.check_url_and_resolve(url, allow_http=True)
    except net_guard.UrlRefused as e:
        raise RuntimeError(f"{purpose}: {e}") from None
