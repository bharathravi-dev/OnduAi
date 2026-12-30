"""Decide whether a web address may be fetched (specification section 14, SSRF).

`check_url` runs before the first request and again for every redirect. A live fetcher must connect to one
of the returned addresses instead of resolving the name again, so the answer cannot change in between.
"""

import ipaddress
import socket
from collections.abc import Callable, Iterable
from dataclasses import dataclass
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit

Resolver = Callable[[str], Iterable[str]]
TRACKING = ("utm_", "gclid", "fbclid", "mc_")


class UrlRefused(ValueError):
    pass


@dataclass(frozen=True)
class CheckedUrl:
    canonical: str
    host: str
    addresses: tuple[str, ...]


def system_resolver(host: str) -> Iterable[str]:
    return {str(info[4][0]) for info in socket.getaddrinfo(host, 443, type=socket.SOCK_STREAM)}


def check_url(url: str, allowed_domains: frozenset[str], resolver: Resolver | None) -> CheckedUrl:
    """`resolver=None` is for fixture sources, which are never fetched over the network."""
    if any(ord(c) <= 32 or c == "\\" for c in url):
        raise UrlRefused("address contains illegal characters")
    try:
        parts = urlsplit(url)
        port = parts.port
        host = (parts.hostname or "").rstrip(".").encode("idna").decode("ascii").lower()
    except ValueError as exc:
        raise UrlRefused("address is malformed") from exc
    if parts.scheme.lower() != "https":
        raise UrlRefused("only https is allowed")
    if parts.username is not None or parts.password is not None:
        raise UrlRefused("address contains a user name")
    if port not in (None, 443):
        raise UrlRefused("port is not allowed")
    if not any(host == d or host.endswith("." + d) for d in allowed_domains):
        raise UrlRefused("site is not on the allowlist")

    addresses: tuple[str, ...] = ()
    if resolver is not None:
        try:
            addresses = tuple(sorted(resolver(host)))
        except OSError as exc:
            raise UrlRefused("site name cannot be resolved") from exc
        # One private answer is enough to refuse: the next lookup could return it.
        if not addresses or not all(_public(a) for a in addresses):
            raise UrlRefused("site resolves to a private address")
    return CheckedUrl(canonical(host, parts.path, parts.query), host, addresses)


def _public(address: str) -> bool:
    ip = ipaddress.ip_address(address.partition("%")[0])
    if isinstance(ip, ipaddress.IPv6Address):
        embedded = ip.ipv4_mapped or ip.sixtofour or (ip.teredo[1] if ip.teredo else None)
        if ip in ipaddress.ip_network("64:ff9b::/96"):
            embedded = ipaddress.IPv4Address(int(ip) & 0xFFFFFFFF)
        if embedded is not None and not embedded.is_global:
            return False
    return ip.is_global and not ip.is_multicast


def canonical(host: str, path: str, query: str) -> str:
    """The same page always gets the same address: no fragment, no tracking parameters."""
    kept = [(k, v) for k, v in parse_qsl(query, keep_blank_values=True) if not k.lower().startswith(TRACKING)]
    return urlunsplit(("https", host, path or "/", urlencode(sorted(kept)), ""))


def site_of(url: str) -> str:
    """The site a page is on, without `www.`. Empty when the address has no host."""
    try:
        return (urlsplit(url).hostname or "").rstrip(".").lower().removeprefix("www.")
    except ValueError:
        return ""
