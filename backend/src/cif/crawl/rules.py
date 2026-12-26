"""What the crawler may visit: URL normalisation, robots.txt (RFC 9309) and an address guard."""

import ipaddress
import socket
import urllib.error
import urllib.request
from urllib.parse import urljoin, urlsplit, urlunsplit

from protego import Protego

USER_AGENT = "CIF-Auditor/0.1 (+https://github.com/abdulla-cc/CIF-)"
ROBOTS_NAME = "CIF-Auditor"
DEFAULT_PORTS = {"http": 80, "https": 443}
MAX_ROBOTS_BYTES = 500 * 1024  # the minimum RFC 9309 asks parsers to support


class Blocked(ValueError):
    """The URL must not be requested."""


def normalise(link: str, base: str = "") -> str | None:
    """Absolute http(s) URL in one canonical spelling, or None if it is not a crawlable link."""
    try:
        parts = urlsplit(urljoin(base, link.strip()))
        port = parts.port
    except ValueError:
        return None
    scheme, host = parts.scheme.lower(), (parts.hostname or "").rstrip(".")
    if scheme not in DEFAULT_PORTS or not host or parts.username is not None:
        return None
    netloc = f"[{host}]" if ":" in host else host
    if port and port != DEFAULT_PORTS[scheme]:
        netloc += f":{port}"
    return urlunsplit((scheme, netloc, parts.path or "/", parts.query, ""))


def origin(url: str) -> tuple[str, str]:
    parts = urlsplit(url)
    return parts.scheme, parts.netloc


def check_address(url: str, allow_private: bool = False) -> None:
    """Raise Blocked unless every address the host resolves to is on the public internet.

    shortcut: the browser resolves the name again later, so a hostile DNS server could answer
    differently (DNS rebinding); pin the resolved address before running CIF as a public service.
    """
    if normalise(url) is None:
        raise Blocked(f"not a plain http(s) URL: {url}")
    if allow_private:
        return
    parts = urlsplit(url)
    try:
        found = socket.getaddrinfo(parts.hostname, parts.port or DEFAULT_PORTS[parts.scheme],
                                   type=socket.SOCK_STREAM)
    except (OSError, UnicodeError) as e:
        raise Blocked(f"cannot resolve {parts.hostname}: {e}") from e
    for *_, address in found:
        ip = ipaddress.ip_address(address[0].split("%")[0])
        ip = getattr(ip, "ipv4_mapped", None) or ip
        if not ip.is_global or ip.is_multicast:
            raise Blocked(f"{parts.hostname} resolves to a non-public address ({ip})")


class _GuardedRedirects(urllib.request.HTTPRedirectHandler):
    max_redirections = 5

    def __init__(self, allow_private: bool):
        self.allow_private = allow_private

    def redirect_request(self, req, fp, code, msg, headers, newurl):
        check_address(newurl, self.allow_private)  # a public site may redirect to a private address
        return super().redirect_request(req, fp, code, msg, headers, newurl)


class Robots:
    """robots.txt for one origin. 4xx means no rules; 5xx or no answer means visit nothing."""

    def __init__(self, url: str, allow_private: bool = False, timeout: float = 15.0):
        robots_url = urljoin(url, "/robots.txt")
        check_address(robots_url, allow_private)
        opener = urllib.request.build_opener(_GuardedRedirects(allow_private))
        request = urllib.request.Request(robots_url, headers={"User-Agent": USER_AGENT})
        try:
            with opener.open(request, timeout=timeout) as response:
                body = response.read(MAX_ROBOTS_BYTES).decode("utf-8", errors="replace")
        except urllib.error.HTTPError as e:
            e.close()
            body = "" if 300 <= e.code < 500 else "User-agent: *\nDisallow: /"
        except (OSError, Blocked):
            body = "User-agent: *\nDisallow: /"
        self._rules = Protego.parse(body)

    def allows(self, url: str) -> bool:
        return self._rules.can_fetch(url, ROBOTS_NAME)

    @property
    def delay(self) -> float:
        return float(self._rules.crawl_delay(ROBOTS_NAME) or 0)
