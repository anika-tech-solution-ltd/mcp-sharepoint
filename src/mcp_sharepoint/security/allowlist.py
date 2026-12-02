"""Domain allowlists for Origin, Host and user email domains.

Pattern syntax (case-insensitive):
  * ``https://claude.ai``            exact origin (scheme + host, default port)
  * ``https://*.contoso.com``        any subdomain of contoso.com (NOT contoso.com itself)
  * ``http://localhost:*``           any port
  * ``mcp.contoso.com`` / ``*.run.app`` / ``localhost:*``   Host header patterns
  * ``contoso.com`` / ``*.contoso.com``                     email domain patterns
"""

from __future__ import annotations

from collections.abc import Iterable
from urllib.parse import urlsplit

_DEFAULT_PORTS = {"http": 80, "https": 443}


def _host_matches(host: str, pattern: str) -> bool:
    host, pattern = host.lower().rstrip("."), pattern.lower().rstrip(".")
    if pattern.startswith("*."):
        suffix = pattern[1:]  # ".contoso.com"
        return host.endswith(suffix) and len(host) > len(suffix)
    return host == pattern


def _split_host_port(value: str) -> tuple[str, str | None]:
    value = value.strip().lower()
    if value.startswith("["):  # IPv6 literal
        end = value.find("]")
        host, rest = value[: end + 1], value[end + 1 :]
        return host, rest[1:] if rest.startswith(":") else None
    if value.count(":") == 1:
        host, port = value.split(":")
        return host, port
    return value, None


def origin_allowed(origin: str, patterns: Iterable[str]) -> bool:
    try:
        parts = urlsplit(origin.strip())
        scheme, host, port = parts.scheme.lower(), parts.hostname, parts.port
    except ValueError:
        return False
    if scheme not in _DEFAULT_PORTS or not host or parts.path not in ("", "/") or parts.username:
        return False
    port = port or _DEFAULT_PORTS[scheme]

    for pattern in patterns:
        p_scheme, _, rest = pattern.lower().partition("://")
        if p_scheme != scheme or not rest:
            continue
        p_host, p_port = _split_host_port(rest.rstrip("/"))
        if not _host_matches(host, p_host.strip("[]")):
            continue
        if p_port == "*" or (p_port is None and port == _DEFAULT_PORTS[scheme]):
            return True
        if p_port is not None and p_port.isdigit() and int(p_port) == port:
            return True
    return False


def host_allowed(host_header: str, patterns: Iterable[str]) -> bool:
    host, port = _split_host_port(host_header)
    if not host:
        return False
    for pattern in patterns:
        p_host, p_port = _split_host_port(pattern)
        if not _host_matches(host, p_host):
            continue
        if p_port == "*" or p_port == port or (p_port is None and port in (None, "80", "443")):
            return True
    return False


def email_domain(identity: str | None) -> str | None:
    if not identity or "@" not in identity:
        return None
    domain = identity.rsplit("@", 1)[1].strip().lower()
    return domain or None


def email_domain_allowed(identity: str | None, patterns: Iterable[str]) -> bool:
    domain = email_domain(identity)
    if domain is None or "#ext#" in (identity or "").lower():
        # Guest UPNs (user_gmail.com#EXT#@tenant.onmicrosoft.com) carry the *host* tenant's
        # domain; never let that masquerade as an allowed domain.
        return False
    return any(_host_matches(domain, p) for p in patterns)
