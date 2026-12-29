"""Network helpers shared across the application.

Currently provides proxy-aware client IP extraction
and SSRF guards for outbound HTTP calls. Lives in
``core/`` so any module — including other ``core/``
modules such as rate limiting — can use it without
creating a dependency on the ``users`` package.
"""

import ipaddress
import re
import socket
import threading
import time
from collections.abc import Sequence
from concurrent.futures import ThreadPoolExecutor
from concurrent.futures import TimeoutError as FutureTimeoutError
from typing import Any
from urllib.parse import urlparse

import httpx2
from fastapi import Request
from starlette.requests import HTTPConnection

import core.config as core_config
import core.exceptions as core_exceptions
import core.logger as core_logger

logger = core_logger.get_logger(__name__)

#: Seconds a resolution of the TRUSTED_PROXIES hostnames is used before they are resolved again.
TRUSTED_PROXY_HOSTNAME_REFRESH_SECONDS = 60.0
_trusted_proxy_hostname_refresh_lock = threading.Lock()
_trusted_proxy_hostname_last_refresh = float("-inf")

# Keep slow OS resolver calls away from asyncio's shared executor. A running
# getaddrinfo call cannot be cancelled, but this cap prevents unresolved OIDC
# hosts from consuming every worker used by unrelated to_thread operations.
_SSRF_DNS_RESOLUTION_TIMEOUT_SECONDS = 5.0
_SSRF_DNS_MAX_WORKERS = 4
# Lookups running or queued. A lookup holds its slot until it really finishes, so
# a caller that gave up on a stuck getaddrinfo still counts against the bound and
# later callers are refused instead of queueing behind it. Large enough that a
# burst of ordinary, fast lookups is absorbed by the queue and only a stalled
# resolver reaches the bound.
_SSRF_DNS_MAX_PENDING = 32
_ssrf_dns_slots = threading.BoundedSemaphore(_SSRF_DNS_MAX_PENDING)
_ssrf_dns_executor: ThreadPoolExecutor | None = None

#: What ``socket.getaddrinfo`` answers: family, type, protocol, canonical name and socket address per record.
type _AddressInfos = Sequence[tuple[socket.AddressFamily, socket.SocketKind, int, str, tuple[Any, ...]]]

# RFC 1123 hostname syntax: labels of 1-63 alphanumeric/hyphen
# characters, separated by dots. Hyphens may not start or end
# a label. Total length is capped at 253 characters.
_HOSTNAME_RE = re.compile(
    r"^(?:[a-z0-9](?:[a-z0-9\-]{0,61}[a-z0-9])?)"  # first label
    r"(?:\.(?:[a-z0-9](?:[a-z0-9\-]{0,61}[a-z0-9])?))*$",  # more
    re.IGNORECASE,
)


def _looks_like_ip(value: str) -> bool:
    """Best-effort check that ``value`` is an IP literal.

    Used by startup/config validation helpers to decide
    whether an entry is an IP literal or a hostname.

    Args:
        value: Candidate IP literal or hostname.

    Returns:
        True when ``value`` is an IPv4/IPv6 literal.
    """
    try:
        ipaddress.ip_address(value)
        return True
    except ValueError:
        return False


def _is_valid_hostname(value: str) -> bool:
    """Return True when value is a syntactically valid hostname.

    Validates RFC 1123 hostname syntax. Rejects values that
    contain URL schemes, ports, or other non-hostname characters
    (e.g., ``caddy:8080`` or ``http://caddy``).

    Args:
        value: Candidate hostname to validate.

    Returns:
        True when value conforms to RFC 1123 hostname syntax.
    """
    return len(value) <= 253 and _HOSTNAME_RE.match(value) is not None


def ascii_hostname(hostname: str) -> str | None:
    """Return a hostname in the ASCII form DNS and HTTP headers take.

    Args:
        hostname: The hostname, which can hold international characters.

    Returns:
        The hostname with its international labels in Punycode, or None when it is not a valid hostname.
    """
    try:
        encoded = hostname.encode("idna").decode("ascii")
    except UnicodeError:
        return None
    return encoded if _is_valid_hostname(encoded) else None


def _resolve_hostname(hostname: str) -> list[str]:
    """Resolve a hostname to a list of IP addresses.

    Called when refreshing TRUSTED_PROXIES hostnames to their
    IP addresses. Uses socket.getaddrinfo() to resolve both
    IPv4 and IPv6 addresses.

    Args:
        hostname: The hostname to resolve (e.g., 'proxy.internal').

    Returns:
        List of resolved IP addresses (e.g., ['10.0.0.5', '10.0.0.6']).
        Returns an empty list if resolution fails (a warning is logged).
    """
    try:
        infos = socket.getaddrinfo(hostname, None)
        ips = [str(info[4][0]) for info in infos]
        # Deduplicate while preserving order
        seen: set[str] = set()
        unique_ips = []
        for ip in ips:
            if ip not in seen:
                seen.add(ip)
                unique_ips.append(ip)
        return unique_ips
    except (socket.gaierror, UnicodeError) as err:
        logger.warning(
            "Could not resolve a TRUSTED_PROXIES hostname",
            extra=core_logger.context(console=True, hostname=hostname, error=type(err).__name__, reason=str(err)),
        )
        return []


def _trusted_proxy_hostname_entries() -> list[str]:
    """Return configured TRUSTED_PROXIES hostnames.

    Returns:
        Hostname entries that need DNS resolution.
    """
    hostnames: list[str] = []
    for configured_entry in core_config.settings.TRUSTED_PROXIES:
        entry = configured_entry.strip()
        if not entry:
            continue
        if entry == "*" or "/" in entry or _looks_like_ip(entry):
            continue
        hostnames.append(entry)
    return hostnames


def _trusted_proxy_hostname_cache_is_fresh(now: float) -> bool:
    """Check whether trusted proxy hostname cache is fresh.

    Args:
        now: Current monotonic timestamp.

    Returns:
        True when the refresh throttle window has not elapsed.
    """
    cache_age = now - _trusted_proxy_hostname_last_refresh
    return cache_age < TRUSTED_PROXY_HOSTNAME_REFRESH_SECONDS


def refresh_trusted_proxy_hostnames(
    *,
    force: bool = False,
    log_success: bool = False,
) -> dict[str, list[str]]:
    """Refresh TRUSTED_PROXIES hostname resolutions.

    Args:
        force: Refresh even when the cache is still fresh.
        log_success: Log successful hostname resolutions.

    Returns:
        Mapping of hostnames to resolved IP addresses.
    """
    global _trusted_proxy_hostname_last_refresh

    hostnames = _trusted_proxy_hostname_entries()
    if not hostnames:
        core_config.settings._resolved_trusted_proxy_ips = set()
        return {}

    now = time.monotonic()
    if not force and _trusted_proxy_hostname_cache_is_fresh(now):
        return {}

    with _trusted_proxy_hostname_refresh_lock:
        now = time.monotonic()
        if not force and _trusted_proxy_hostname_cache_is_fresh(now):
            return {}

        resolved_map: dict[str, list[str]] = {}
        all_resolved_ips: set[str] = set()
        for hostname in hostnames:
            ips = _resolve_hostname(hostname)
            if not ips:
                continue

            resolved_map[hostname] = ips
            all_resolved_ips.update(ips)
            if log_success:
                logger.info(
                    "Resolved a TRUSTED_PROXIES hostname",
                    extra=core_logger.context(console=True, hostname=hostname, addresses=ips),
                )

        core_config.settings._resolved_trusted_proxy_ips = all_resolved_ips
        _trusted_proxy_hostname_last_refresh = now

    return resolved_map


def _is_trusted_peer(peer_ip: str) -> bool:
    """Check whether ``peer_ip`` is in the TRUSTED_PROXIES allow-list.

    Supports exact IPs and CIDR notation. The special value ``"*"``
    (the default) trusts every peer. Also supports resolved hostnames
    (cached from startup resolution). An IPv4-mapped IPv6 address, which is
    how a dual-stack socket reports an IPv4 peer, is also trusted when its
    IPv4 address is.

    Args:
        peer_ip: The direct TCP-connection IP of the caller.

    Returns:
        True if the peer is trusted, False otherwise.
    """
    trusted = core_config.settings.TRUSTED_PROXIES
    if trusted == ["*"]:
        return True
    try:
        addr = ipaddress.ip_address(peer_ip)
        if isinstance(addr, ipaddress.IPv6Address) and addr.ipv4_mapped and _is_trusted_peer(str(addr.ipv4_mapped)):
            return True
        for entry in trusted:
            entry = entry.strip()
            if not entry:
                continue
            try:
                network = ipaddress.ip_network(entry, strict=False)
                if addr in network:
                    return True
            except ValueError:
                # Entry is not a valid network — compare as plain string
                if peer_ip == entry:
                    return True
    except ValueError:
        pass

    hostnames = _trusted_proxy_hostname_entries()
    if not hostnames:
        return False

    resolved_ips = core_config.settings._resolved_trusted_proxy_ips
    return peer_ip in resolved_ips


def get_user_agent(request: Request) -> str:
    """Return the request's ``User-Agent`` header, or an empty string when it has none.

    Args:
        request: Request object with headers.

    Returns:
        The user agent string.
    """
    return request.headers.get("user-agent", "")


def client_network(ip_address: str) -> str:
    """Reduce an address to the network one client controls: an IPv6 address to its /64, IPv4 unchanged.

    An IPv6 client usually holds a whole /64, so keying by the exact address would let it rotate
    through addresses. An IPv4-mapped IPv6 address is its IPv4 address. A value that is not an IP
    literal (such as ``"unknown"``) is returned as is.

    Args:
        ip_address: A client address as :func:`get_ip_address` returns it.

    Returns:
        The IPv4 address, the IPv6 /64 network in CIDR form, or the input when it is not an IP.
    """
    try:
        address = ipaddress.ip_address(ip_address)
    except ValueError:
        return ip_address
    if isinstance(address, ipaddress.IPv6Address):
        if address.ipv4_mapped is not None:
            return str(address.ipv4_mapped)
        return str(ipaddress.ip_network(f"{address}/64", strict=False))
    return str(address)


_MAX_PORT = 65535


def _forwarded_hop_address(hop: str) -> str | None:
    """Read the IP address of one ``X-Forwarded-For`` hop, dropping an optional port.

    Accepts ``1.2.3.4``, ``1.2.3.4:5678``, ``2001:db8::1``, ``[2001:db8::1]`` and ``[2001:db8::1]:443``.

    Args:
        hop: One comma-separated entry of the header, already stripped.

    Returns:
        The address without a port, or None when the hop is not an IP address.
    """
    host, port = hop, None
    if hop.startswith("["):
        host, bracket, rest = hop[1:].partition("]")
        if not bracket or (rest and not rest.startswith(":")):
            return None
        port = rest[1:] if rest else None
    elif hop.count(":") == 1:
        host, _, port = hop.partition(":")
    if port is not None and not (port.isascii() and port.isdigit() and int(port) <= _MAX_PORT):
        return None
    return host if _looks_like_ip(host) else None


def get_ip_address(request: HTTPConnection) -> str:
    """Extract client IP address from request, respecting TRUSTED_PROXIES.

    Proxy headers (``X-Forwarded-For``, ``X-Real-IP``) are only trusted
    when the direct TCP peer matches an entry in ``TRUSTED_PROXIES``.
    This prevents attackers from spoofing their IP by injecting those
    headers on direct connections.

    Every ``X-Forwarded-For`` line is combined into one list (RFC 9110
    section 5.3), which is read right to left; the first hop that is not
    itself a trusted proxy is the client. Proxies append to the header, so
    entries a client prepends are ignored. If every hop is trusted (always the
    case for ``TRUSTED_PROXIES=["*"]``) the leftmost entry is used, which a
    client can forge. A hop is an IP address with an optional port. A hop the
    walk reaches that is not one makes the peer address the result.

    When ``TRUSTED_PROXIES`` is ``["*"]`` all peers are trusted, which is only
    safe when nothing but a proxy can reach the application. An empty list (the
    default in every environment) trusts no proxy.

    Args:
        request: Request or WebSocket with headers and client info.

    Returns:
        Client IP address or "unknown" if indeterminate.
    """
    peer_ip = request.client.host if request.client else None

    if peer_ip and _is_trusted_peer(peer_ip):
        # Peer is a trusted proxy — honour the forwarded headers
        forwarded_for = ",".join(request.headers.getlist("X-Forwarded-For"))
        hops = [hop.strip() for hop in forwarded_for.split(",") if hop.strip()]
        if hops:
            trusted_hops: list[str] = []
            for hop in reversed(hops):
                address = _forwarded_hop_address(hop)
                if address is None:
                    return peer_ip
                if not _is_trusted_peer(address):
                    return address
                trusted_hops.append(address)
            # Every hop is a trusted proxy, so the original client was one too
            return trusted_hops[-1]

        real_ip = request.headers.get("X-Real-IP")
        if real_ip and _looks_like_ip(real_ip):
            return real_ip

    # Untrusted peer or no peer info — use the raw socket IP
    return peer_ip or "unknown"


# Schemes the application is willing to dial. Anything
# else (file://, gopher://, ftp://, data://, javascript:)
# is rejected outright.
_ALLOWED_OUTBOUND_SCHEMES: frozenset[str] = frozenset({"http", "https"})


def _is_private_or_reserved(
    addr: ipaddress.IPv4Address | ipaddress.IPv6Address,
) -> bool:
    """Return True if ``addr`` belongs to any non-routable range.

    Combines every "do not dial" predicate Python's
    ``ipaddress`` module exposes: private (RFC1918,
    fc00::/7), loopback, link-local, multicast,
    unspecified (0.0.0.0, ::), reserved, and anything
    else that is not globally routable, such as shared
    address space (100.64.0.0/10, used by CGNAT and
    overlay networks) which ``is_private`` misses. Any
    of these would let an attacker pivot to internal
    infrastructure or cloud metadata services.
    """
    return (
        addr.is_private
        or addr.is_loopback
        or addr.is_link_local
        or addr.is_multicast
        or addr.is_unspecified
        or addr.is_reserved
        or not addr.is_global
    )


def _load_ssrf_allowlist() -> tuple[
    frozenset[str],
    tuple[ipaddress.IPv4Network | ipaddress.IPv6Network, ...],
]:
    """Split the configured allowlist into hostnames and IP networks.

    Entries have already been validated by the
    ``SSRF_ALLOWED_HOSTS`` field validator in
    :mod:`core.config`. This helper just classifies them
    for the lookup below.
    """
    hosts: set[str] = set()
    networks: list[ipaddress.IPv4Network | ipaddress.IPv6Network] = []
    for entry in core_config.settings.SSRF_ALLOWED_HOSTS:
        try:
            networks.append(ipaddress.ip_network(entry, strict=False))
        except ValueError:
            hosts.add(entry.lower())
    return frozenset(hosts), tuple(networks)


def _is_ssrf_allowlisted(
    hostname: str,
    addr: ipaddress.IPv4Address | ipaddress.IPv6Address,
) -> bool:
    """Return True if ``hostname`` or ``addr`` is allowlisted.

    The allowlist is only consulted when the resolved
    address would otherwise be rejected by
    :func:`_is_private_or_reserved`. Both the hostname
    (exact, case-insensitive) and the resolved IP (CIDR
    membership) are checked so administrators can opt
    in by either dimension.
    """
    hosts, networks = _load_ssrf_allowlist()
    if hostname.lower() in hosts:
        return True
    return any(addr in network for network in networks)


# Reasons a destination is refused. Phrased to read correctly after either
# ``"URL "`` (reject_private_url) or a host value (host_rejection_reason), so the
# two entry points share one set of checks and one vocabulary.
_UNRESOLVABLE = "hostname could not be resolved"
_UNPARSEABLE = "resolves to an unparseable address"
_NON_PUBLIC = "resolves to a non-public address"
_RESOLUTION_BUSY = "hostname resolution is busy, try again"
_RESOLUTION_TIMED_OUT = "hostname resolution timed out"
_NOT_AN_AUTHORITY = "is not a bare host[:port] authority"
_TLS_REQUIRED = "must use https unless its host is in SSRF_ALLOWED_HOSTS"


def _getaddrinfo_bounded(hostname: str, *, purpose: str | None) -> tuple[_AddressInfos, str | None]:
    """Resolve a hostname on the dedicated SSRF pool, waiting at most ``_SSRF_DNS_RESOLUTION_TIMEOUT_SECONDS``.

    The guarded lookups run on request threads (an identity-provider sign-in) as well as on jobs, and a stalled
    resolver would hold the calling thread for as long as the OS resolver retries. A running ``getaddrinfo``
    cannot be cancelled, so a lookup holds its slot until it really finishes: a saturated pool is refused at
    once rather than queued behind a stuck lookup.

    Args:
        hostname: The hostname to resolve, without a port.
        purpose: Optional audit tag for the outbound call, for the log.

    Returns:
        The resolver's answers and ``None``, or no answers and the reason the lookup was refused.

    Raises:
        socket.gaierror: When the name does not resolve.
        UnicodeError: When the name cannot be IDNA-encoded.
    """
    if not _ssrf_dns_slots.acquire(blocking=False):
        logger.warning(
            "SSRF hostname resolution is saturated",
            extra=core_logger.context(purpose=purpose or "unspecified"),
        )
        return (), _RESOLUTION_BUSY
    try:
        future = _get_ssrf_dns_executor().submit(socket.getaddrinfo, hostname, None)
    except BaseException:
        _ssrf_dns_slots.release()
        raise
    future.add_done_callback(lambda _: _ssrf_dns_slots.release())
    try:
        return future.result(timeout=_SSRF_DNS_RESOLUTION_TIMEOUT_SECONDS), None
    except FutureTimeoutError:
        logger.warning(
            "SSRF hostname resolution timed out",
            extra=core_logger.context(purpose=purpose or "unspecified"),
        )
        return (), _RESOLUTION_TIMED_OUT


def _resolve_checked_addresses(
    hostname: str,
    *,
    purpose: str | None = None,
) -> tuple[tuple[str, ...], str | None]:
    """Resolve a hostname and return its validated addresses or rejection reason.

    Resolves every A/AAAA record and requires all of them to be public unicast.
    A single private/loopback/link-local answer rejects the host — this defends
    against DNS rebinding, where an attacker-controlled name returns a public IP
    on the first lookup and a private IP on the next.

    An address that would otherwise be rejected is permitted when it (or its
    hostname) is covered by ``SSRF_ALLOWED_HOSTS``; every such hit is logged so
    operators can review what the exception is being used for.

    Args:
        hostname: The hostname to resolve, without a port.
        purpose: Optional short tag identifying the outbound call, used only for
            audit logging.

    Returns:
        Validated addresses and ``None``, or no addresses and a reason string.
    """
    try:
        infos, reason = _getaddrinfo_bounded(hostname, purpose=purpose)
    except socket.gaierror, UnicodeError:
        # UnicodeError: the name cannot be IDNA-encoded (an empty or over-long label), so it names no host
        return (), _UNRESOLVABLE
    if reason is not None:
        return (), reason

    addresses: list[str] = []
    for info in infos:
        ip_text = info[4][0]
        try:
            addr = ipaddress.ip_address(ip_text)
        except ValueError:
            # Defensive: if the resolver hands back something we
            # can't parse, treat it as unsafe.
            return (), _UNPARSEABLE
        if _is_private_or_reserved(addr):
            if _is_ssrf_allowlisted(hostname, addr):
                # Audit trail: every allowlisted private destination is logged
                # so operators can review what the SSRF exception is used for.
                logger.info(
                    "SSRF allowlist hit: dialing a private address",
                    extra=core_logger.context(hostname=hostname, address=ip_text, purpose=purpose or "unspecified"),
                )
            else:
                return (), _NON_PUBLIC
        normalized_address = str(addr)
        if normalized_address not in addresses:
            addresses.append(normalized_address)
    if not addresses:
        return (), _UNRESOLVABLE
    return tuple(addresses), None


def _address_rejection_reason(hostname: str, *, purpose: str | None = None) -> str | None:
    """Return why ``hostname`` must not be dialed, or None when every address is safe."""
    _, reason = _resolve_checked_addresses(hostname, purpose=purpose)
    return reason


def host_rejection_reason(host: str | None, *, purpose: str | None = None) -> str | None:
    """Return why an operator-configured ``host[:port]`` must not be dialed, or None.

    The host-authority counterpart to :func:`reject_private_url`, for callers
    handed a bare authority from configuration rather than a full URL, and which
    must *degrade* (disable the feature) rather than fail a request — so this
    returns a reason instead of raising.

    It adds one check the URL form does not need: the configured value must be a
    plain ``host[:port]``. A value carrying a scheme, path, or credentials would
    otherwise be interpolated into a URL by the caller and silently redirect the
    request elsewhere — ``"evil.example.com/x"`` becomes
    ``"https://evil.example.com/x/reverse"``, whose hostname check passes.

    Args:
        host: The configured host authority, or ``None``.
        purpose: Optional short tag identifying the outbound call, used only for
            audit logging.

    Returns:
        A short human-readable reason, or ``None`` when the host may be dialed.
    """
    if host is None:
        return _NOT_AN_AUTHORITY

    hostname, separator, port = host.rpartition(":")
    if not separator:
        hostname = host
    elif not (port.isdigit() and len(port) <= 5):
        return _NOT_AN_AUTHORITY

    if not _is_valid_hostname(hostname):
        return _NOT_AN_AUTHORITY

    return _address_rejection_reason(hostname, purpose=purpose)


def _outbound_url_hostname(url: str) -> tuple[str | None, str | None]:
    """Check the parts of an outbound URL that need no DNS lookup.

    Args:
        url: Fully-qualified outbound URL.

    Returns:
        The hostname and ``None``, or ``None`` and a safe reason the URL is refused.
    """
    try:
        parsed = urlparse(url)
    except ValueError:
        return None, "Malformed URL"

    if parsed.scheme.lower() not in _ALLOWED_OUTBOUND_SCHEMES:
        return None, "URL scheme is not permitted"

    if not parsed.hostname:
        return None, "URL has no hostname"

    return parsed.hostname, None


def _plaintext_http_allowed(hostname: str, addresses: tuple[str, ...]) -> bool:
    """Return True when ``SSRF_ALLOWED_HOSTS`` covers the host by name or every resolved address.

    Args:
        hostname: The URL's hostname.
        addresses: The addresses the hostname resolved to.

    Returns:
        True when the operator allowlisted the host, so plain ``http`` may be dialed.
    """
    hosts, networks = _load_ssrf_allowlist()
    if hostname.lower() in hosts:
        return True
    return all(any(ipaddress.ip_address(address) in network for network in networks) for address in addresses)


def resolve_url_addresses(
    url: str,
    *,
    purpose: str | None = None,
    require_tls: bool = False,
) -> tuple[tuple[str, ...], str | None]:
    """Resolve an outbound URL to validated addresses or a rejection reason.

    Args:
        url: Fully-qualified outbound URL.
        purpose: Optional audit tag for allowlisted private destinations.
        require_tls: Refuse an ``http`` URL unless its host is allowlisted by name or every address it
            resolves to is covered by ``SSRF_ALLOWED_HOSTS``.

    Returns:
        Validated addresses and ``None``, or no addresses and a safe reason.
    """
    hostname, reason = _outbound_url_hostname(url)
    if hostname is None:
        return (), reason

    addresses, reason = _resolve_checked_addresses(hostname, purpose=purpose)
    if reason is not None:
        return addresses, f"URL {reason}"
    if require_tls and urlparse(url).scheme.lower() == "http" and not _plaintext_http_allowed(hostname, addresses):
        return (), f"URL {_TLS_REQUIRED}"
    return addresses, None


def url_rejection_reason(url: str, *, purpose: str | None = None, require_tls: bool = False) -> str | None:
    """Return why an outbound URL must not be dialed, or ``None``.

    Args:
        url: Fully-qualified outbound URL.
        purpose: Optional audit tag for allowlisted private destinations.
        require_tls: Refuse plain ``http`` unless the host is in ``SSRF_ALLOWED_HOSTS``.

    Returns:
        A safe client-facing reason, or ``None`` when the URL may be dialed.
    """
    _, reason = resolve_url_addresses(url, purpose=purpose, require_tls=require_tls)
    return reason


def reject_private_url(url: str, *, purpose: str | None = None, require_tls: bool = False) -> None:
    """Refuse to dial URLs that resolve to private/internal hosts.

    Mitigates Server-Side Request Forgery (SSRF) by
    enforcing two checks before any outbound HTTP call:

    1. The scheme must be ``http`` or ``https``.
    2. Every address the hostname resolves to (both A
       and AAAA records) must be a public unicast
       address. A single private/loopback/link-local
       answer aborts the request — this defends against
       DNS rebinding where an attacker-controlled host
       returns a public IP on the first lookup and a
       private IP on the next.

    This is a time-of-check guard: it refuses the URL but does not control which
    address the connection uses. A caller that sends the request must do so through
    :class:`PinnedAddressTransport`, which dials only an address that passed these
    checks, so a name that resolves differently on the next lookup cannot redirect
    the connection.

    Args:
        url: The fully-qualified URL the caller intends
            to fetch.
        purpose: Optional short tag identifying the
            outbound call (e.g. ``"oidc_discovery"``).
            Used only for audit logging when a private
            destination is allowed via
            ``SSRF_ALLOWED_HOSTS``; never trusted as a
            security boundary.
        require_tls: Also refuse an ``http`` URL unless its
            host is allowlisted by name or every address it
            resolves to is covered by ``SSRF_ALLOWED_HOSTS``.

    Raises:
        InvalidInputError: If the URL is malformed,
            uses a forbidden scheme, has no hostname,
            resolves to any non-public address that
            is not covered by the
            ``SSRF_ALLOWED_HOSTS`` allowlist, or is plain
            ``http`` while ``require_tls`` is set and its
            host is not allowlisted.
    """
    reason = url_rejection_reason(url, purpose=purpose, require_tls=require_tls)
    if reason is not None:
        raise core_exceptions.InvalidInputError(reason)


class PinnedAddressTransport(httpx2.BaseTransport):
    """HTTP transport that dials only an address the SSRF guard has checked.

    Each request resolves its URL's host through :func:`resolve_url_addresses` (TLS required unless
    ``SSRF_ALLOWED_HOSTS`` covers the host) and connects to one of the validated addresses, so the
    connection cannot land on an address the guard did not see, whatever the name resolves to later.
    The request keeps its ``Host`` header, and the ``sni_hostname`` extension keeps the original
    hostname as the TLS server name, so certificate verification still covers the hostname.

    A refused destination raises :class:`httpx2.ConnectError`. When a validated address does not
    accept the connection, the next one is tried.
    """

    def __init__(self, *, purpose: str, transport: httpx2.BaseTransport | None = None) -> None:
        """Wrap the transport that opens the connections.

        Args:
            purpose: Audit tag for allowlisted private destinations.
            transport: Transport that sends the pinned request; a default ``httpx2.HTTPTransport`` when omitted.
        """
        self._purpose = purpose
        self._transport = transport if transport is not None else httpx2.HTTPTransport()

    def handle_request(self, request: httpx2.Request) -> httpx2.Response:
        """Send a request to one of the host's validated addresses.

        Args:
            request: The request, addressed by hostname.

        Returns:
            The response.

        Raises:
            httpx2.ConnectError: If the destination is refused or no validated address accepts the connection.
        """
        original_url = request.url
        addresses, reason = resolve_url_addresses(str(original_url), purpose=self._purpose, require_tls=True)
        if reason is not None:
            raise httpx2.ConnectError(reason, request=request)

        request.extensions = {**request.extensions, "sni_hostname": original_url.raw_host.decode("ascii")}
        last_error: httpx2.ConnectError | httpx2.ConnectTimeout | None = None
        try:
            for address in addresses:
                request.url = original_url.copy_with(host=address)
                try:
                    return self._transport.handle_request(request)
                except (httpx2.ConnectError, httpx2.ConnectTimeout) as err:
                    last_error = err
        finally:
            request.url = original_url
        if last_error is None:
            raise httpx2.ConnectError(_UNRESOLVABLE, request=request)
        raise last_error

    def close(self) -> None:
        """Close the wrapped transport."""
        self._transport.close()


def _get_ssrf_dns_executor() -> ThreadPoolExecutor:
    """Return the dedicated SSRF DNS executor, creating it on first use.

    Returns:
        The process-wide thread pool that runs hostname resolution.
    """
    global _ssrf_dns_executor
    if _ssrf_dns_executor is None:
        _ssrf_dns_executor = ThreadPoolExecutor(max_workers=_SSRF_DNS_MAX_WORKERS, thread_name_prefix="ssrf-dns")
    return _ssrf_dns_executor


def shutdown_ssrf_dns_executor() -> None:
    """Shut the SSRF DNS executor down, if it was ever started.

    Called from the API lifespan. Queued lookups are cancelled, so a caller still
    waiting on one is cancelled with it, and the call does not wait for a running
    ``getaddrinfo``, which cannot be interrupted.
    """
    global _ssrf_dns_executor
    if _ssrf_dns_executor is None:
        return
    _ssrf_dns_executor.shutdown(wait=False, cancel_futures=True)
    _ssrf_dns_executor = None
