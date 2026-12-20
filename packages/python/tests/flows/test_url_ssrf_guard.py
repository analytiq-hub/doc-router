"""Tests for outbound HTTP SSRF guard (`url_ssrf_guard`)."""

from __future__ import annotations

import asyncio

import pytest

from analytiq_data.flows.url_ssrf_guard import validate_http_url_allowed, validate_http_url_allowed_async

pytestmark = pytest.mark.ci  # uv run tests ci: representative fast sample


def test_blocks_loopback_ipv4() -> None:
    with pytest.raises(RuntimeError, match="internal or reserved"):
        validate_http_url_allowed("http://127.0.0.1:8080/path")


def test_blocks_private_ipv4() -> None:
    with pytest.raises(RuntimeError, match="internal or reserved"):
        validate_http_url_allowed("https://10.0.0.1/")


def test_blocks_metadata_link_local_ipv4() -> None:
    with pytest.raises(RuntimeError, match="internal or reserved"):
        validate_http_url_allowed("http://169.254.169.254/latest/meta-data/")


def test_blocks_localhost_hostname() -> None:
    with pytest.raises(RuntimeError, match="not allowed"):
        validate_http_url_allowed("http://localhost/foo")


def test_allows_public_literal_ipv4() -> None:
    """No DNS; ensures blocklist does not reject all outbound traffic."""

    validate_http_url_allowed("http://8.8.8.8/", purpose="test")


def test_async_allows_public_literal_ipv4() -> None:
    """Async guard matches literal-IP shortcut (no executor DNS)."""

    async def _run() -> None:
        await validate_http_url_allowed_async("http://8.8.8.8/", purpose="test")

    asyncio.run(_run())


def test_async_blocks_loopback_hostname() -> None:
    async def _run() -> None:
        await validate_http_url_allowed_async("http://localhost/foo")

    with pytest.raises(RuntimeError, match="not allowed"):
        asyncio.run(_run())


def test_blocks_carrier_grade_nat() -> None:
    with pytest.raises(RuntimeError, match="internal or reserved"):
        validate_http_url_allowed("http://100.64.0.1/")


def test_blocks_nat64_embedded_internal_address() -> None:
    with pytest.raises(RuntimeError, match="internal or reserved"):
        validate_http_url_allowed("http://[64:ff9b::a00:1]/")  # 10.0.0.1 behind NAT64


def test_blocks_ipv4_mapped_ipv6_loopback() -> None:
    with pytest.raises(RuntimeError, match="internal or reserved"):
        validate_http_url_allowed("http://[::ffff:127.0.0.1]/")


def test_refuses_unresolvable_host_instead_of_skipping_check() -> None:
    with pytest.raises(RuntimeError, match="cannot be resolved"):
        validate_http_url_allowed("http://does-not-exist.invalid/")


def test_refuses_credentials_in_url() -> None:
    with pytest.raises(RuntimeError, match="user name or password"):
        validate_http_url_allowed("https://user:pw@8.8.8.8/")


def test_message_names_the_purpose() -> None:
    with pytest.raises(RuntimeError, match="^Webhook: "):
        validate_http_url_allowed("http://10.0.0.1/", purpose="Webhook")


def test_allow_list_permits_listed_cidr_and_host(monkeypatch) -> None:
    monkeypatch.setenv("OUTBOUND_ALLOW_HOSTS", "10.20.0.0/16, localhost")
    validate_http_url_allowed("http://10.20.3.4/")
    validate_http_url_allowed("http://localhost/x")
    with pytest.raises(RuntimeError):
        validate_http_url_allowed("http://10.21.0.1/")  # outside the listed range
