from ipaddress import ip_address
from urllib.parse import urlsplit


def normalize_content_hosts(hosts: tuple[str, ...] | list[str]) -> tuple[str, ...]:
    """Normalize exact DNS hostnames; wildcards, URLs, ports, and IPs are rejected."""
    normalized: set[str] = set()
    for raw_host in hosts:
        host = raw_host.strip().rstrip(".").lower()
        if not host or "://" in host or "/" in host or ":" in host or "*" in host:
            raise ValueError("Approved content hosts must be exact DNS hostnames")
        try:
            host = host.encode("idna").decode("ascii")
        except UnicodeError as exc:
            raise ValueError("Approved content host is not a valid DNS name") from exc
        try:
            ip_address(host)
        except ValueError:
            pass
        else:
            raise ValueError("IP addresses cannot be approved as content hosts")
        if len(host) > 253 or any(
            not label or len(label) > 63 or label.startswith("-") or label.endswith("-")
            or not all(char.isalnum() or char == "-" for char in label)
            for label in host.split(".")
        ):
            raise ValueError("Approved content host is not a valid DNS name")
        normalized.add(host)
    return tuple(sorted(normalized))


def is_approved_content_url(url: str, approved_hosts: tuple[str, ...] | list[str]) -> bool:
    """Check an article URL against exact approved hosts before any network request."""
    try:
        parsed = urlsplit(url)
        hostname = parsed.hostname
        port = parsed.port
    except ValueError:
        return False
    if (
        parsed.scheme.lower() != "https"
        or not hostname
        or parsed.username is not None
        or parsed.password is not None
        or port not in (None, 443)
    ):
        return False
    try:
        normalized_host = normalize_content_hosts([hostname])[0]
    except (IndexError, ValueError):
        return False
    approved = set(normalize_content_hosts(list(approved_hosts)))
    return normalized_host in approved
