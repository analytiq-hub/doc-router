"""Outbound request guard (Phase 0 S5, docs/aws_marketplace_ami_plan.md): ``net_guard`` address
rules, the allow-list, ``GuardedTransport`` (checked and pinned on every hop, against a local
server and a fake resolver), webhook delivery and webhook save. Transport tests are ported from
doc-orchestrator (tests/flows/test_flow_http_guard.py)."""

import os
from unittest.mock import AsyncMock, patch

import httpx
import pytest
from bson import ObjectId

import analytiq_data as ad
from analytiq_data import net_guard
from analytiq_data.net_guard import GuardedTransport, HostUnresolved, UrlRefused

from .conftest_utils import TEST_TEAM_ID, client, get_auth_headers
from .webhook_receiver import Receiver

pytestmark = pytest.mark.ci  # uv run tests ci: representative fast sample

assert os.environ["ENV"] == "pytest"


@pytest.fixture
def server():
    s = Receiver()
    yield s
    s.close()


@pytest.fixture(autouse=True)
def _no_allow_list(monkeypatch):
    monkeypatch.delenv("OUTBOUND_ALLOW_HOSTS", raising=False)


def _resolver(table: dict[str, str]):
    """A DNS stand-in: each host name to one address; any other name does not resolve."""

    async def resolve(host, port):
        if host not in table:
            raise OSError(f"no such host {host}")
        return [table[host]]

    return resolve


async def _post(url, transport, **kw):
    async with httpx.AsyncClient(transport=transport, trust_env=False, **kw) as c:
        return await c.post(url, content=b"{}")


# --- address rules ------------------------------------------------------------------------------


@pytest.mark.parametrize(
    "address",
    [
        "127.0.0.1",          # loopback
        "10.1.2.3",           # private
        "172.17.0.2",         # private (default Docker bridge)
        "192.168.1.10",       # private
        "169.254.169.254",    # link-local: cloud metadata endpoint
        "100.64.0.1",         # carrier-grade NAT
        "0.0.0.0",            # unspecified
        "224.0.0.1",          # multicast
        "240.0.0.1",          # reserved
        "::1",                # IPv6 loopback
        "fe80::1",            # IPv6 link-local
        "fd00::1",            # IPv6 unique local
        "::ffff:10.0.0.1",    # IPv4-mapped private
        "64:ff9b::a00:1",     # NAT64 of 10.0.0.1
        "64:ff9b:1::1",       # local-use NAT64 prefix
        "2002:0a00:0001::1",  # 6to4 of 10.0.0.1
    ],
)
def test_internal_addresses_refused(address):
    with pytest.raises(UrlRefused, match="internal or reserved"):
        net_guard.check_address(address)


@pytest.mark.parametrize("address", ["93.184.216.34", "8.8.8.8", "2606:4700:4700::1111", "64:ff9b::808:808"])
def test_public_addresses_allowed(address):
    net_guard.check_address(address)


def test_allow_list_parses_hosts_ips_and_cidrs():
    allowed = net_guard.parse_allow_list(" erp.corp.local , 10.20.0.0/16,192.168.5.7 ,, ")
    assert allowed.allows_host("ERP.corp.local.")
    assert not allowed.allows_host("other.corp.local")
    import ipaddress

    assert allowed.allows_address(ipaddress.ip_address("10.20.9.9"))
    assert allowed.allows_address(ipaddress.ip_address("192.168.5.7"))
    assert not allowed.allows_address(ipaddress.ip_address("192.168.5.8"))


def test_allow_list_cidr_permits_internal_address(monkeypatch):
    monkeypatch.setenv("OUTBOUND_ALLOW_HOSTS", "10.20.0.0/16")
    net_guard.check_address("10.20.1.1")
    with pytest.raises(UrlRefused):
        net_guard.check_address("10.21.1.1")


def test_a_url_with_another_scheme_or_credentials_is_refused():
    with pytest.raises(UrlRefused):
        net_guard.check_url("ftp://files.example/", allow_http=True)
    with pytest.raises(UrlRefused, match="user name or password"):
        net_guard.check_url("https://u:p@api.example/", allow_http=True)
    with pytest.raises(UrlRefused, match="https://"):
        net_guard.check_url("http://api.example/")  # http only when allowed
    assert net_guard.check_url("http://api.example/", allow_http=True).port == 80


# --- GuardedTransport -----------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_a_name_that_resolves_to_an_internal_address_is_refused(server):
    transport = GuardedTransport(resolver=_resolver({"hooks.example": "10.0.0.5"}))
    with pytest.raises(UrlRefused, match="internal"):
        await _post("http://hooks.example/x", transport)
    assert server.requests == []


@pytest.mark.asyncio
async def test_a_name_with_one_internal_address_among_public_ones_is_refused():
    async def resolve(host, port):
        return ["93.184.216.34", "10.0.0.5"]

    with pytest.raises(UrlRefused, match="internal"):
        await _post("https://mixed.example/", GuardedTransport(resolver=resolve))


@pytest.mark.asyncio
async def test_a_name_that_does_not_resolve_is_refused_not_let_through():
    transport = GuardedTransport(resolver=_resolver({}))
    with pytest.raises(HostUnresolved, match="cannot be resolved"):
        await _post("https://nowhere.example/", transport)


@pytest.mark.asyncio
async def test_a_literal_internal_ip_is_refused(server):
    with pytest.raises(UrlRefused, match="internal"):
        await _post(server.url(), GuardedTransport())
    assert server.requests == []


@pytest.mark.asyncio
async def test_the_connection_goes_to_the_checked_address_whatever_dns_says(server):
    """``rebind.invalid`` resolves nowhere for the system: the request still arrives, because the
    connection is made to the address the guard checked; ``Host`` keeps the name."""
    transport = GuardedTransport(allow_private=True, resolver=_resolver({"rebind.invalid": "127.0.0.1"}))
    r = await _post(server.url(host="rebind.invalid"), transport)
    assert r.status_code == 200
    assert server.requests[0]["headers"]["host"].startswith("rebind.invalid")


@pytest.mark.asyncio
async def test_allow_listed_host_reaches_an_internal_address(server, monkeypatch):
    monkeypatch.setenv("OUTBOUND_ALLOW_HOSTS", "erp.invalid")
    transport = GuardedTransport(resolver=_resolver({"erp.invalid": "127.0.0.1"}))
    r = await _post(server.url(host="erp.invalid"), transport)
    assert r.status_code == 200


@pytest.mark.asyncio
async def test_allow_listed_cidr_reaches_an_internal_address(server, monkeypatch):
    monkeypatch.setenv("OUTBOUND_ALLOW_HOSTS", "127.0.0.0/8")
    r = await _post(server.url(), GuardedTransport())
    assert r.status_code == 200


@pytest.mark.asyncio
async def test_each_redirect_hop_is_resolved_checked_and_pinned(server):
    server.status, server.location = 307, server.url(host="second.invalid", path="/next")
    table = {"first.invalid": "127.0.0.1", "second.invalid": "127.0.0.1"}
    transport = GuardedTransport(allow_private=True, resolver=_resolver(table))
    with pytest.raises(httpx.TooManyRedirects):
        await _post(server.url(host="first.invalid"), transport, follow_redirects=True, max_redirects=1)
    assert [q["headers"]["host"].split(":")[0] for q in server.requests] == ["first.invalid", "second.invalid"]


@pytest.mark.asyncio
async def test_a_redirect_to_an_internal_address_is_refused(server, monkeypatch):
    """The first host passes (the stand-in check allows the local server's address); the
    redirect's host resolves to an internal address and is refused before any connection."""
    real = net_guard.check_address

    def check(address: str, **kw) -> None:
        if address != "127.0.0.1":
            real(address, **kw)

    monkeypatch.setattr(net_guard, "check_address", check)
    server.status, server.location = 307, server.url(host="internal.invalid")
    table = {"public.invalid": "127.0.0.1", "internal.invalid": "10.0.0.5"}
    transport = GuardedTransport(resolver=_resolver(table))
    with pytest.raises(UrlRefused, match="internal"):
        await _post(server.url(host="public.invalid"), transport, follow_redirects=True)
    assert len(server.requests) == 1


@pytest.mark.asyncio
async def test_a_proxy_is_checked_without_its_credentials_and_refused_when_internal():
    transport = GuardedTransport(
        proxy="http://user:secret@10.0.0.1:3128",
        resolver=_resolver({"api.example": "93.184.216.34"}),
    )
    with pytest.raises(UrlRefused, match="internal"):
        await _post("https://api.example/x", transport)


# --- HTTP node: the production client is guarded ----------------------------------------------------


@pytest.mark.asyncio
async def test_http_node_builds_its_client_with_the_guarded_transport():
    from analytiq_data.flows.nodes.http_request import FlowsHttpRequestNode

    real_client = httpx.AsyncClient
    captured = {}

    def capture(**kw):
        captured.update(kw)
        return real_client(**{**kw, "transport": httpx.MockTransport(lambda r: httpx.Response(200, json={}, request=r))})

    ctx = ad.flows.ExecutionContext(
        team_id="team1", execution_id="ex1", flow_id="f1", flow_revid="r1",
        mode="manual", trigger_data={}, run_data={}, analytiq_client=None,
    )
    with patch("analytiq_data.flows.validate_http_url_allowed_async", AsyncMock()), patch(
        "analytiq_data.flows.nodes.http_request.httpx.AsyncClient", side_effect=capture
    ):
        await FlowsHttpRequestNode().execute(
            ctx,
            {"id": "h1", "parameters": {"method": "GET", "url": "https://example.com/x", "body_mode": "none"}},
            [[ad.flows.FlowItem(json={}, binary={}, meta={}, paired_item=None)]],
        )
    assert isinstance(captured["transport"], GuardedTransport)
    assert captured["transport"].verify is True


# --- webhook delivery -----------------------------------------------------------------------------


def _delivery(url: str) -> dict:
    return {
        "_id": ObjectId(),
        "event_type": "document.uploaded",
        "event_id": "evt_1",
        "target_url": url,
        "auth_type": "header",
        "payload": {"event_id": "evt_1"},
    }


@pytest.mark.asyncio
async def test_webhook_to_internal_address_fails_without_connecting(server):
    with patch("analytiq_data.webhooks.dispatch.mark_failed", new_callable=AsyncMock) as failed, patch(
        "analytiq_data.webhooks.dispatch.mark_retry", new_callable=AsyncMock
    ) as retry:
        await ad.webhooks.send_delivery(object(), _delivery(server.url()))
    assert failed.called and not retry.called
    assert failed.call_args.kwargs["error"].startswith("refused:")
    assert server.requests == []


@pytest.mark.asyncio
async def test_webhook_to_metadata_endpoint_fails():
    with patch("analytiq_data.webhooks.dispatch.mark_failed", new_callable=AsyncMock) as failed:
        await ad.webhooks.send_delivery(object(), _delivery("http://169.254.169.254/latest/meta-data/"))
    assert "internal" in failed.call_args.kwargs["error"]


@pytest.mark.asyncio
async def test_webhook_with_credentials_in_url_fails():
    with patch("analytiq_data.webhooks.dispatch.mark_failed", new_callable=AsyncMock) as failed:
        await ad.webhooks.send_delivery(object(), _delivery("https://user:pw@93.184.216.34/hook"))
    assert "user name or password" in failed.call_args.kwargs["error"]


@pytest.mark.asyncio
async def test_webhook_unresolvable_host_is_retried_not_sent():
    with patch("analytiq_data.webhooks.dispatch.mark_retry", new_callable=AsyncMock) as retry, patch(
        "analytiq_data.webhooks.dispatch.mark_failed", new_callable=AsyncMock
    ) as failed:
        await ad.webhooks.send_delivery(object(), _delivery("https://does-not-exist.invalid/hook"))
    assert retry.called and not failed.called
    assert "cannot be resolved" in retry.call_args.kwargs["error"]


@pytest.mark.asyncio
async def test_webhook_to_allow_listed_receiver_is_delivered(server, monkeypatch):
    monkeypatch.setenv("OUTBOUND_ALLOW_HOSTS", "127.0.0.1")
    with patch("analytiq_data.webhooks.dispatch.mark_delivered", new_callable=AsyncMock) as delivered:
        await ad.webhooks.send_delivery(object(), _delivery(server.url()))
    assert delivered.called
    assert len(server.requests) == 1


@pytest.mark.asyncio
async def test_webhook_redirect_is_not_followed(server, monkeypatch):
    monkeypatch.setenv("OUTBOUND_ALLOW_HOSTS", "127.0.0.1")
    server.status, server.location = 307, server.url(path="/elsewhere")
    with patch("analytiq_data.webhooks.dispatch.mark_failed", new_callable=AsyncMock) as failed, patch(
        "analytiq_data.webhooks.dispatch.mark_retry", new_callable=AsyncMock
    ), patch("analytiq_data.webhooks.dispatch.mark_delivered", new_callable=AsyncMock) as delivered:
        await ad.webhooks.send_delivery(object(), _delivery(server.url()))
    assert not delivered.called
    assert [r["path"] for r in server.requests] == ["/hook"]  # the Location was not requested
    assert failed.called and failed.call_args.kwargs["http_status"] == 307


@pytest.mark.asyncio
async def test_webhook_reads_at_most_the_capped_response(server, monkeypatch):
    monkeypatch.setenv("OUTBOUND_ALLOW_HOSTS", "127.0.0.1")
    server.reply = b"x" * (ad.webhooks.dispatch.WEBHOOK_MAX_RESPONSE_BYTES * 4)
    with patch("analytiq_data.webhooks.dispatch.mark_delivered", new_callable=AsyncMock) as delivered:
        await ad.webhooks.send_delivery(object(), _delivery(server.url()))
    assert delivered.called
    assert len(delivered.call_args.kwargs["response_text"]) <= 2048


@pytest.mark.asyncio
async def test_read_capped_stops_at_the_limit():
    class _Resp:
        async def aiter_bytes(self):
            for _ in range(100):
                yield b"a" * 1000

    data = await ad.webhooks.dispatch._read_capped(_Resp(), 2500)
    assert data == b"a" * 2500


# --- webhook save ---------------------------------------------------------------------------------


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "url",
    ["http://127.0.0.1:8000/x", "http://169.254.169.254/latest/", "https://user:pw@example.com/hook", "http://[::1]/"],
)
async def test_webhook_create_refuses_internal_or_credential_urls(test_db, mock_auth, url):
    response = client.post(
        f"/v0/teams/{TEST_TEAM_ID}/webhooks",
        json={"name": "bad", "enabled": True, "url": url, "events": ["document.uploaded"]},
        headers=get_auth_headers(),
    )
    assert response.status_code == 422, response.text


@pytest.mark.asyncio
async def test_webhook_create_allows_allow_listed_internal_url(test_db, mock_auth, monkeypatch):
    monkeypatch.setenv("OUTBOUND_ALLOW_HOSTS", "10.0.0.0/8")
    response = client.post(
        f"/v0/teams/{TEST_TEAM_ID}/webhooks",
        json={"name": "erp", "enabled": True, "url": "http://10.1.2.3/hook", "events": ["document.uploaded"]},
        headers=get_auth_headers(),
    )
    assert response.status_code == 201, response.text


@pytest.mark.asyncio
async def test_webhook_update_refuses_internal_url(test_db, mock_auth):
    created = client.post(
        f"/v0/teams/{TEST_TEAM_ID}/webhooks",
        json={"name": "ok", "enabled": True, "url": "https://93.184.216.34/hook", "events": ["document.uploaded"]},
        headers=get_auth_headers(),
    )
    assert created.status_code == 201, created.text
    response = client.put(
        f"/v0/teams/{TEST_TEAM_ID}/webhooks/{created.json()['id']}",
        json={"url": "http://10.0.0.1/hook"},
        headers=get_auth_headers(),
    )
    assert response.status_code == 422, response.text
