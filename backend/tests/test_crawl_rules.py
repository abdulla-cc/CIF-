import threading
from contextlib import contextmanager
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest

from cif.crawl import rules
from cif.crawl.rules import Blocked, Robots, check_address, normalise, origin

BASE = "https://shop.example/a/page.html?x=1"


@pytest.mark.parametrize(("link", "expected"), [
    ("other.html", "https://shop.example/a/other.html"),
    ("../b/", "https://shop.example/b/"),
    ("#section", "https://shop.example/a/page.html?x=1"),
    ("HTTPS://SHOP.example:443", "https://shop.example/"),
    ("http://shop.example:8080/x#y", "http://shop.example:8080/x"),
    ("//cdn.example/x", "https://cdn.example/x"),
    ("/p?b=2&a=1", "https://shop.example/p?b=2&a=1"),
    ("http://[::1]:80/", "http://[::1]/"),
    ("mailto:a@b.c", None),
    ("javascript:alert(1)", None),
    ("tel:123", None),
    ("https://user:pw@shop.example/", None),
    ("http://shop.example:99999/", None),
    ("http://[broken", None),
])
def test_normalise(link, expected):
    assert normalise(link, BASE) == expected


def test_origin_separates_scheme_host_and_port():
    assert origin("https://a.example/x") == origin("https://a.example/y?z")
    assert len({origin(u) for u in ("https://a.example/", "http://a.example/",
                                    "https://b.a.example/", "https://a.example:8443/")}) == 4


@pytest.mark.parametrize("host", [
    "127.0.0.1", "[::1]", "10.0.0.5", "192.168.1.1", "172.16.0.1", "169.254.169.254", "0.0.0.0",
    "[::ffff:127.0.0.1]", "[fd00::1]", "100.64.0.1", "224.0.0.1", "2130706433", "localhost",
])
def test_private_addresses_are_blocked(host):
    with pytest.raises(Blocked):
        check_address(f"http://{host}/")
    check_address(f"http://{host}/", allow_private=True)


def test_every_resolved_address_must_be_public(monkeypatch):
    def resolver(*ips):
        return lambda *a, **k: [(2, 1, 6, "", (ip, 80)) for ip in ips]

    monkeypatch.setattr(rules.socket, "getaddrinfo", resolver("93.184.216.34"))
    check_address("http://shop.example/")
    monkeypatch.setattr(rules.socket, "getaddrinfo", resolver("93.184.216.34", "10.0.0.1"))
    with pytest.raises(Blocked, match="non-public"):
        check_address("http://shop.example/")
    with pytest.raises(Blocked):
        check_address("file:///etc/passwd", allow_private=True)


@contextmanager
def robots_server(status, body="", location=None):
    class Handler(BaseHTTPRequestHandler):
        def do_GET(self):
            self.send_response(status)
            if location:
                self.send_header("Location", location)
            self.end_headers()
            self.wfile.write(body.encode())

        def log_message(self, *args):
            pass

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    try:
        yield f"http://127.0.0.1:{server.server_port}"
    finally:
        server.shutdown()
        server.server_close()


def test_robots_rules_wildcards_and_delay():
    body = "User-agent: *\nDisallow: /private/\nDisallow: /*.pdf$\nCrawl-delay: 3"
    with robots_server(200, body) as url:
        robots = Robots(url + "/some/page", allow_private=True)
    assert robots.allows(url + "/index.html")
    assert not robots.allows(url + "/private/secret.html")
    assert not robots.allows(url + "/files/a.pdf")
    assert robots.delay == 3


@pytest.mark.parametrize(("status", "allowed"), [(404, True), (403, True), (500, False), (503, False)])
def test_missing_robots_allows_but_server_errors_do_not(status, allowed):
    with robots_server(status) as url:
        assert Robots(url, allow_private=True).allows(url + "/") is allowed


def test_unreachable_or_unsafe_robots_means_visit_nothing(monkeypatch):
    with robots_server(200) as url:
        pass  # the server is gone now
    assert not Robots(url, allow_private=True, timeout=3).allows(url + "/")

    real, calls = rules.check_address, []

    def first_hop_is_public(target, allow_private=False):
        calls.append(target)
        if len(calls) > 1:
            real(target, allow_private)

    monkeypatch.setattr(rules, "check_address", first_hop_is_public)
    with robots_server(302, location="http://169.254.169.254/latest") as url:
        assert not Robots(url).allows(url + "/")
    assert calls[-1].startswith("http://169.254.169.254")
