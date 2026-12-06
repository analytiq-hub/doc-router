"""A guard for outbound requests to URLs that users chose (webhooks, the flows HTTP node, flow
credential requests). Ported from doc-orchestrator (``analytiq_data/net_guard.py``).

The server sits inside a private network (Docker network, VPC, cluster), so a URL is a way to
reach whatever the server can reach: other containers (``backend:8000``, ``mongodb``), internal
services, the cloud metadata endpoint. Checking the URL is not enough (DNS can change between the
check and the connection), so a request goes to an address that was checked:

- ``check_url``: scheme, host, no credentials in the URL (no DNS).
- ``resolve_checked``: resolves the host and checks **every** address of the answer; a name that
  does not resolve is refused rather than let through unchecked.
- ``PinnedBackend``: connects to that checked address (the original host name stays in the
  request, for ``Host`` and for the TLS server name and certificate check), so DNS rebinding
  cannot swap the target.
- ``GuardedTransport``: does all of this for an httpx client, on every request and redirect hop.

On-prem installs legitimately call internal systems (an ERP, a webhook receiver on the company
network). ``OUTBOUND_ALLOW_HOSTS`` (comma-separated host names, IP addresses and CIDR ranges,
empty by default) lists the internal targets that are allowed.
"""

from __future__ import annotations

import asyncio
import ipaddress
import os
import socket
from collections.abc import Awaitable, Callable, Iterable
from dataclasses import dataclass
from urllib.parse import urlsplit

import httpcore
import httpx

Resolver = Callable[[str, int], Awaitable[list[str]]]
IPAddress = ipaddress.IPv4Address | ipaddress.IPv6Address


class UrlRefused(ValueError):
    """The URL is not allowed (the message says why, for the person who typed it)."""


class HostUnresolved(UrlRefused):
    """The host name has no address now: unlike a refusal, this can pass (a DNS outage)."""


@dataclass(frozen=True)
class CheckedUrl:
    url: str
    scheme: str
    host: str
    port: int
    target: str  # the path and query, as the request line has it


# --- allow-list ---------------------------------------------------------------------------------


@dataclass(frozen=True)
class AllowList:
    hosts: frozenset[str]
    networks: tuple[ipaddress.IPv4Network | ipaddress.IPv6Network, ...]

    def allows_host(self, host: str) -> bool:
        return host.lower().rstrip(".") in self.hosts

    def allows_address(self, ip: IPAddress) -> bool:
        return any(ip in net for net in self.networks if net.version == ip.version)


def parse_allow_list(raw: str | None) -> AllowList:
    hosts: set[str] = set()
    networks: list[ipaddress.IPv4Network | ipaddress.IPv6Network] = []
    for entry in (raw or "").split(","):
        entry = entry.strip()
        if not entry:
            continue
        try:
            networks.append(ipaddress.ip_network(entry, strict=False))
        except ValueError:
            hosts.add(entry.lower().rstrip("."))
    return AllowList(frozenset(hosts), tuple(networks))


def allow_list() -> AllowList:
    """``OUTBOUND_ALLOW_HOSTS``, read on each call so tests and restarts see changes."""
    return parse_allow_list(os.getenv("OUTBOUND_ALLOW_HOSTS"))


# --- address checks -----------------------------------------------------------------------------

# IPv6 forms that carry an IPv4 address a gateway may forward to (Python's ``is_global`` says True
# for the well-known NAT64 prefix): the IPv4 address inside is checked. The local-use NAT64 prefix
# is the network's own choice of mapping, so it is refused as a whole.
_NAT64 = ipaddress.ip_network("64:ff9b::/96")
_NAT64_LOCAL = ipaddress.ip_network("64:ff9b:1::/48")


def _embedded_ipv4(ip: ipaddress.IPv6Address) -> ipaddress.IPv4Address | None:
    if ip.ipv4_mapped is not None:
        return ip.ipv4_mapped
    if ip in _NAT64:
        return ipaddress.IPv4Address(int(ip) & 0xFFFFFFFF)
    return ip.sixtofour  # 2002::/16, None otherwise


def _address_refused(ip: IPAddress) -> bool:
    if isinstance(ip, ipaddress.IPv6Address):
        if ip in _NAT64_LOCAL:
            return True
        inner = _embedded_ipv4(ip)
        if inner is not None:
            return _address_refused(inner)
    return (
        ip.is_loopback
        or ip.is_private
        or ip.is_link_local
        or ip.is_multicast
        or ip.is_unspecified
        or ip.is_reserved
        or not ip.is_global  # carrier-grade NAT (100.64/10) and the other non-global ranges
    )


def check_address(address: str, *, allowed: AllowList | None = None) -> None:
    """Refuse an internal, metadata, multicast, unspecified or reserved address (unless listed in
    ``OUTBOUND_ALLOW_HOSTS``)."""
    try:
        ip = ipaddress.ip_address(address.split("%", 1)[0])
    except ValueError:
        raise UrlRefused(f"'{address}' is not an IP address") from None
    if not _address_refused(ip):
        return
    if (allowed or allow_list()).allows_address(ip):
        return
    raise UrlRefused(
        f"The address {ip} is internal or reserved, which is not allowed "
        "(an administrator can allow it with OUTBOUND_ALLOW_HOSTS)"
    )


def check_url(url: str, *, allow_private: bool = False, allow_http: bool = False) -> CheckedUrl:
    """The URL's own checks (no DNS): ``https`` (``http`` too when ``allow_http`` or
    ``allow_private``), a host, no credentials, a valid port. Raises ``UrlRefused``."""
    if not url or url != url.strip() or any(c.isspace() for c in url):
        raise UrlRefused("The URL is empty or has spaces in it")
    try:
        parts = urlsplit(url)
        port = parts.port
    except ValueError:
        raise UrlRefused("The URL is not valid") from None
    scheme = parts.scheme.lower()
    if scheme not in ("https", "http") or (scheme == "http" and not (allow_private or allow_http)):
        raise UrlRefused(
            "The URL must start with http:// or https://"
            if allow_http
            else "The URL must start with https://"
        )
    if not parts.hostname:
        raise UrlRefused("The URL has no host")
    if parts.username is not None or parts.password is not None:
        raise UrlRefused("The URL must not carry a user name or password: use a header instead")
    host = parts.hostname
    target = parts.path or "/"
    if parts.query:
        target += "?" + parts.query
    return CheckedUrl(
        url=url,
        scheme=scheme,
        host=host,
        port=port or (443 if scheme == "https" else 80),
        target=target,
    )


async def system_resolver(host: str, port: int) -> list[str]:
    infos = await asyncio.get_running_loop().getaddrinfo(
        host, port, type=socket.SOCK_STREAM, proto=socket.IPPROTO_TCP
    )
    return list(dict.fromkeys(info[4][0] for info in infos))


def _literal_ip(host: str) -> IPAddress | None:
    try:
        return ipaddress.ip_address(host.strip("[]"))
    except ValueError:
        return None


def _check_addresses(checked: CheckedUrl, addresses: list[str], *, allow_private: bool) -> list[str]:
    if not addresses:
        raise HostUnresolved(f"The host name '{checked.host}' cannot be resolved")
    allowed = allow_list()
    if allow_private or allowed.allows_host(checked.host):
        return addresses
    for address in addresses:
        check_address(address, allowed=allowed)
    return addresses


async def resolve_checked(
    checked: CheckedUrl, *, allow_private: bool = False, resolver: Resolver = system_resolver
) -> list[str]:
    """The addresses of the host, **all** checked. A name with one bad address among good ones is
    refused as a whole (an attacker's DNS can alternate)."""
    ip = _literal_ip(checked.host)
    if ip is not None:
        addresses = [str(ip)]
    else:
        try:
            addresses = await resolver(checked.host, checked.port)
        except OSError:
            raise HostUnresolved(f"The host name '{checked.host}' cannot be resolved") from None
    return _check_addresses(checked, addresses, allow_private=allow_private)


def resolve_checked_sync(checked: CheckedUrl, *, allow_private: bool = False) -> list[str]:
    """``resolve_checked`` with blocking DNS (for synchronous callers)."""
    ip = _literal_ip(checked.host)
    if ip is not None:
        addresses = [str(ip)]
    else:
        try:
            infos = socket.getaddrinfo(
                checked.host, checked.port, type=socket.SOCK_STREAM, proto=socket.IPPROTO_TCP
            )
        except OSError:
            raise HostUnresolved(f"The host name '{checked.host}' cannot be resolved") from None
        addresses = list(dict.fromkeys(info[4][0] for info in infos))
    return _check_addresses(checked, addresses, allow_private=allow_private)


async def check_url_and_resolve(
    url: str, *, allow_http: bool = True, allow_private: bool = False, resolver: Resolver = system_resolver
) -> CheckedUrl:
    """``check_url`` plus ``resolve_checked``: a pre-check with a clear error before any request."""
    checked = check_url(url, allow_private=allow_private, allow_http=allow_http)
    await resolve_checked(checked, allow_private=allow_private, resolver=resolver)
    return checked


# --- pinned transport ---------------------------------------------------------------------------


class PinnedBackend(httpcore.AsyncNetworkBackend):
    """Connects to the checked address for a host name, whatever DNS says now. The request still
    names the host, so ``Host`` and the TLS server name (and the certificate check) are the
    original."""

    def __init__(self, pinned: dict[str, str]):
        self._pinned = pinned
        self._inner = httpcore.AnyIOBackend()

    async def connect_tcp(
        self,
        host: str,
        port: int,
        timeout: float | None = None,
        local_address: str | None = None,
        socket_options: Iterable | None = None,
    ):
        address = self._pinned.get(host)
        if address is None:  # never reached for another host: each request is pinned first
            raise httpcore.ConnectError(f"'{host}' was not checked")
        return await self._inner.connect_tcp(
            address,
            port,
            timeout=timeout,
            local_address=local_address,
            socket_options=socket_options,
        )

    async def connect_unix_socket(self, path, timeout=None, socket_options=None):
        raise httpcore.ConnectError("Unix sockets are not allowed")

    async def sleep(self, seconds: float) -> None:
        await self._inner.sleep(seconds)


class GuardedTransport(httpx.AsyncBaseTransport):
    """An httpx transport for URLs a user chose, redirects included.

    Each request, every redirect hop included, is checked before it is sent: the URL
    (``check_url``), then **every** address its host resolves to (``resolve_checked``); the
    connection is then made to a checked address (``PinnedBackend``). So DNS cannot change the
    target between the check and the connection (rebinding), and a name that does not resolve is
    refused, not let through unchecked. A refusal raises ``UrlRefused`` from the client's call.

    ``allow_http``: plain ``http`` to public addresses.
    ``proxy``: the proxy's own address is checked and pinned. The target is still checked by its
    name and by the addresses this server resolves; the proxy makes that connection, and a name
    only the proxy can resolve is let through to it.
    """

    def __init__(
        self,
        *,
        verify: bool = True,
        proxy: str | None = None,
        allow_http: bool = True,
        allow_private: bool = False,
        resolver: Resolver = system_resolver,
    ) -> None:
        self.verify = verify
        self.proxy_url = proxy
        self._pins: dict[str, str] = {}
        self._allow_http = allow_http
        self._allow_private = allow_private
        self._resolver = resolver
        self._proxy = None
        if proxy:
            # A proxy's URL may carry its user name and password: checked without them.
            parts = urlsplit(proxy)
            bare = parts._replace(netloc=parts.netloc.rpartition("@")[2]).geturl()
            self._proxy = check_url(bare, allow_private=allow_private, allow_http=True)
        self._inner = httpx.AsyncHTTPTransport(verify=verify, proxy=proxy, trust_env=False)
        # httpx has no option for the network backend: it is set on its connection pool (an
        # ``httpcore.AsyncConnectionPool``, or ``AsyncHTTPProxy`` with a proxy).
        self._inner._pool._network_backend = PinnedBackend(self._pins)

    async def _pin(self, checked: CheckedUrl) -> None:
        addresses = await resolve_checked(
            checked, allow_private=self._allow_private, resolver=self._resolver
        )
        self._pins[checked.host] = addresses[0]

    async def handle_async_request(self, request: httpx.Request) -> httpx.Response:
        checked = check_url(
            str(request.url), allow_private=self._allow_private, allow_http=self._allow_http
        )
        if self._proxy is None:
            await self._pin(checked)
        else:
            await self._pin(self._proxy)
            try:
                await resolve_checked(
                    checked, allow_private=self._allow_private, resolver=self._resolver
                )
            except HostUnresolved:
                pass  # resolved by the proxy
        return await self._inner.handle_async_request(request)

    async def aclose(self) -> None:
        await self._inner.aclose()
