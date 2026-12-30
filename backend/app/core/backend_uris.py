"""What makes the address of a platform backend unusable, judged without connecting to it.

The platform refuses the same addresses, but only while it builds its backends, which connects to Redis, and it names
its own setting rather than the environment variable. ``core.config.Settings`` applies these rules first. No message
repeats an address, because it may hold a password.
"""

from pathlib import PurePosixPath
from urllib.parse import parse_qs, urlsplit

_REDIS_SCHEMES = ("redis", "rediss", "unix")

STATE_SCHEMES = ("memory", *_REDIS_SCHEMES)
EVENTS_SCHEMES = ("memory", *_REDIS_SCHEMES, "none")
STORAGE_SCHEMES = ("local", "s3", "none")
LOCK_SCHEMES = ("noop", "postgres-advisory")
AUDIT_COPY_SCHEMES = ("file", "s3")


def _redis_problem(name: str, uri: str) -> str | None:
    """Return why a Redis address cannot be parsed, or ``None``."""
    try:
        _ = urlsplit(uri).port
    except ValueError:
        return (
            f"{name} is not a valid Redis address: it must look like redis://[user:password@]host[:port][/database], "
            "with the special characters of the password percent-encoded"
        )
    return None


def _s3_problem(name: str, uri: str) -> str | None:
    """Return why an ``s3://`` address names no usable bucket or endpoint, or ``None``."""
    try:
        parts = urlsplit(uri)
        endpoint_url = parse_qs(parts.query).get("endpoint_url", [None])[0]
        endpoint = None if endpoint_url is None else urlsplit(endpoint_url)
    except ValueError:
        return f"{name} is not a valid address: it must look like s3://bucket/prefix"
    if not parts.netloc:
        return f"{name} has no bucket: it must look like s3://bucket/prefix"
    if "@" in parts.netloc:
        return f"{name} must not carry credentials; set AWS_ACCESS_KEY_ID and AWS_SECRET_ACCESS_KEY instead"
    if endpoint is None:
        return None
    if endpoint.scheme not in ("http", "https") or not endpoint.hostname:
        return f"{name} has an endpoint_url that is not an http(s):// address"
    if "@" in endpoint.netloc:
        return f"{name} has an endpoint_url that carries credentials"
    return None


def _file_problem(name: str, uri: str) -> str | None:
    """Return why a ``file://`` address is not an absolute directory, or ``None``."""
    parts = urlsplit(uri)
    if parts.netloc or parts.query or parts.fragment or not PurePosixPath(parts.path).is_absolute():
        return f"{name} must be file:///absolute/directory"
    return None


def _lock_problem(name: str, uri: str) -> str | None:
    """Return why a lock address names a server, which no lock connects to, or ``None``."""
    scheme, _, rest = uri.partition("://")
    if rest:
        return f"{name} takes nothing after {scheme}://: the lock uses the main database"
    return None


def uri_problem(name: str, uri: str, schemes: tuple[str, ...]) -> str | None:
    """Say why no backend can serve an address.

    Args:
        name: The environment variable that holds the address, for the message.
        uri: The address.
        schemes: The schemes a backend of this capability exists for, in lower case as they must be written.

    Returns:
        The problem, without any part of the address but its scheme, or ``None`` when a backend can be built from it.
    """
    scheme, separator, _ = uri.partition("://")
    if not separator:
        return f"{name} is not a scheme://... address"
    if scheme not in schemes:
        supported = ", ".join(f"{supported}://" for supported in schemes)
        return f"{name} has the unsupported scheme '{scheme}'; the supported ones are {supported}"
    if scheme in _REDIS_SCHEMES:
        return _redis_problem(name, uri)
    if scheme == "s3":
        return _s3_problem(name, uri)
    if scheme == "file":
        return _file_problem(name, uri)
    if scheme in LOCK_SCHEMES:
        return _lock_problem(name, uri)
    return None
