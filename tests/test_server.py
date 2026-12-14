import threading
import urllib.error
import urllib.request
from http.server import ThreadingHTTPServer
from zoneinfo import ZoneInfo

import pytest

TZ = ZoneInfo("America/Los_Angeles")
KEY = "testkey123"


@pytest.fixture
def server(cr, fixtures_dir):
    url = (fixtures_dir / "sample.ics").as_uri()

    def transform_fn(raw):
        return cr.transform(raw, TZ)

    cache = cr.FeedCache(url, 300, transform_fn)
    httpd = ThreadingHTTPServer(("127.0.0.1", 0), cr.make_handler(cache, KEY))
    thread = threading.Thread(target=httpd.serve_forever, daemon=True)
    thread.start()
    yield f"http://127.0.0.1:{httpd.server_address[1]}"
    httpd.shutdown()
    httpd.server_close()


@pytest.fixture
def broken_server(cr):
    cache = cr.FeedCache("http://127.0.0.1:9/nothing.ics", 300, lambda raw: raw)
    httpd = ThreadingHTTPServer(("127.0.0.1", 0), cr.make_handler(cache, ""))
    thread = threading.Thread(target=httpd.serve_forever, daemon=True)
    thread.start()
    yield f"http://127.0.0.1:{httpd.server_address[1]}"
    httpd.shutdown()
    httpd.server_close()


def get(url):
    try:
        with urllib.request.urlopen(url, timeout=10) as resp:
            return resp.status, resp.headers, resp.read()
    except urllib.error.HTTPError as exc:
        return exc.code, exc.headers, exc.read()


def test_healthz(server):
    status, _, body = get(f"{server}/healthz")
    assert status == 200 and body == b"ok\n"


@pytest.mark.parametrize("path", ["/calendar.ics", "/oncall.ics", "/anything.ics"])
def test_feed_with_key(server, path):
    status, headers, body = get(f"{server}{path}?key={KEY}")
    assert status == 200
    assert headers["Content-Type"].startswith("text/calendar")
    assert b"DTSTART;VALUE=DATE:20261207" in body


@pytest.mark.parametrize("query", ["", "?key=", "?key=wrong", f"?key={KEY}x"])
def test_bad_key_forbidden(server, query):
    status, _, body = get(f"{server}/calendar.ics{query}")
    assert status == 403
    assert b"BEGIN:VCALENDAR" not in body


@pytest.mark.parametrize("path", ["/", "/foo", "/.ics", "/a/b.ics", "/calendar.ics.bak"])
def test_unknown_paths_404(server, path):
    status, _, _ = get(f"{server}{path}?key={KEY}")
    assert status == 404


def test_upstream_failure_returns_502(broken_server):
    status, _, body = get(f"{broken_server}/calendar.ics")
    assert status == 502
    assert b"127.0.0.1:9" not in body


def test_webcal_scheme_rewritten(cr):
    cache = cr.FeedCache("webcal://example.com/feed.ics", 60, lambda raw: raw)
    assert cache.url == "https://example.com/feed.ics"


def test_logs_never_contain_key_or_source(cr, server, caplog):
    caplog.set_level("INFO")
    get(f"{server}/calendar.ics?key={KEY}")
    text = caplog.text
    assert KEY not in text
    assert "sample.ics" not in text
