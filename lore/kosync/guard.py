"""Which sync-server addresses LORE may call, by mode.

The sync server's address is typed by a user, and LORE's server makes the
request: on the hosted site (multi mode, not self-host) that is server-side
request forgery waiting to happen, the reason the hosted site refuses a local
model's base URL outright (lore.inference.providers.openai_compatible). A
KOSync server is a public service there, so the hosted site allows it under
`PublicOnly`:

- the address is https://, with no user name or password in it;
- its host resolves to public addresses only: never private (10/8,
  172.16/12, 192.168/16, fc00::/7), loopback, link-local (169.254/16, where
  cloud metadata lives, fe80::/10), shared (100.64/10), multicast, reserved
  or unspecified, nor an IPv4-mapped IPv6 form of one;
- that check runs again on EVERY request, and the connection goes to the
  very address that was checked (the URL's host is replaced by the IP; TLS
  still verifies the certificate for the real name, through SNI). A DNS
  answer that changes between the check and the connection (DNS rebinding)
  therefore cannot steer LORE inward;
- redirects are never followed (lore.kosync.client), so a public server
  cannot send LORE to an inner one either.

Self-host and local mode allow any http(s) address (`AnyAddress`): a server
on the owner's own network is the point there, as the self-host admin's local
model address is (lore.selfhost).
"""
from __future__ import annotations

import ipaddress
import socket
from collections.abc import Callable
from urllib.parse import urlsplit

import httpx

Resolver = Callable[[str, int], list[str]]


class AddressRefused(ValueError):
    """The address may not be called; the message is for the reader."""


def _system_resolve(host: str, port: int) -> list[str]:
    infos = socket.getaddrinfo(host, port, type=socket.SOCK_STREAM)
    return list(dict.fromkeys(info[4][0] for info in infos))


def public_ip(text: str) -> bool:
    """Whether an address is one LORE may reach from the hosted site."""
    try:
        ip = ipaddress.ip_address(text.split("%", 1)[0])
    except ValueError:
        return False
    if isinstance(ip, ipaddress.IPv6Address):
        mapped = ip.ipv4_mapped or ip.sixtofour
        if mapped is not None:
            ip = mapped
    return ip.is_global and not ip.is_multicast and not ip.is_reserved


def split_base(url: str) -> tuple[str, str, int]:
    """(scheme, host, port) of a base URL, or AddressRefused in plain words."""
    raw = (url or "").strip()
    try:
        parts = urlsplit(raw)
        port = parts.port
    except ValueError:
        raise AddressRefused("That address could not be read.") from None
    if parts.scheme not in ("http", "https") or not parts.hostname:
        raise AddressRefused("The server address starts with https:// (or http://),"
                             " for example https://sync.example.com.")
    if parts.username or parts.password:
        raise AddressRefused("Put the user name and password in their own boxes,"
                             " not in the address.")
    if parts.query or parts.fragment:
        raise AddressRefused("The server address has no ? or # part.")
    return parts.scheme, parts.hostname, port or (443 if parts.scheme == "https" else 80)


class AnyAddress:
    """Self-host and local mode: any http(s) address, LAN included.

    `trust_self_signed` (LORE_KOSYNC_TRUST_SELF_SIGNED=1, self-host and local
    mode only): skip certificate checks. The official koreader-sync-server
    image serves https only, with a self-signed certificate, so on a LAN
    without a reverse proxy it is otherwise unreachable. The hosted site never
    offers this (PublicOnly)."""

    hosted = False

    def __init__(self, trust_self_signed: bool = False) -> None:
        self.trust_self_signed = trust_self_signed

    def check_base(self, url: str) -> None:
        split_base(url)

    def transport(self, inner: httpx.BaseTransport | None = None) -> httpx.BaseTransport:
        return inner or httpx.HTTPTransport(verify=not self.trust_self_signed)


class PublicOnly:
    """The hosted site: https only, public addresses only, checked per request."""

    hosted = True

    def __init__(self, resolve: Resolver | None = None) -> None:
        self._resolve = resolve or _system_resolve

    def check_base(self, url: str) -> None:
        scheme, host, port = split_base(url)
        if scheme != "https":
            raise AddressRefused("On lore.jrvn.site the sync server's address must start"
                                 " with https://.")
        self.vetted(host, port)

    def vetted(self, host: str, port: int) -> str:
        """A public address `host` resolves to; AddressRefused when it resolves
        to any address that is not public, or to none."""
        try:
            literal = ipaddress.ip_address(host.strip("[]"))
        except ValueError:
            literal = None
        if literal is not None:
            addresses = [str(literal)]
        else:
            try:
                addresses = self._resolve(host, port)
            except OSError:
                raise AddressRefused(f"Couldn't find a server called {host}.") from None
        if not addresses:
            raise AddressRefused(f"Couldn't find a server called {host}.")
        if not all(public_ip(a) for a in addresses):
            raise AddressRefused("That address is on a private network. The hosted site can"
                                 " only reach sync servers on the public internet.")
        return addresses[0]

    def transport(self, inner: httpx.BaseTransport | None = None) -> httpx.BaseTransport:
        return _Pinned(self, inner or httpx.HTTPTransport())


class _Pinned(httpx.BaseTransport):
    """Every request: check the host again and connect to the address checked."""

    def __init__(self, guard: PublicOnly, inner: httpx.BaseTransport) -> None:
        self._guard, self._inner = guard, inner

    def handle_request(self, request: httpx.Request) -> httpx.Response:
        url = request.url
        if url.scheme != "https":
            raise AddressRefused("On lore.jrvn.site the sync server's address must start"
                                 " with https://.")
        host = url.host
        ip = self._guard.vetted(host, url.port or 443)
        if ip != host:
            request.url = url.copy_with(host=ip)
            # The Host header keeps the name; TLS checks the certificate for it.
            request.extensions = {**request.extensions, "sni_hostname": host}
        return self._inner.handle_request(request)

    def close(self) -> None:
        self._inner.close()
