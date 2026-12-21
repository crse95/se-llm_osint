import pytest
import requests

from llm_osint import cache_utils, link_scraping
from llm_osint.link_scraping import chunk_and_strip_html


@pytest.fixture(autouse=True)
def tmp_cache(monkeypatch, tmp_path):
    monkeypatch.setitem(cache_utils.cache_options, "cache", True)
    monkeypatch.setitem(cache_utils.cache_options, "cache_dir", str(tmp_path))


def _words(chunks):
    return sum(c.count("word") for c in chunks)


def test_long_leaf_text_is_kept():
    html = "<p>" + "word " * 2000 + "</p>"
    chunks = chunk_and_strip_html(html, 4000)
    assert _words(chunks) == 2000
    assert all(len(c) <= 4000 for c in chunks)


def test_direct_text_next_to_child_tags_is_kept():
    html = "<div>" + "word " * 2000 + "<b>bold</b></div>"
    chunks = chunk_and_strip_html(html, 4000)
    assert _words(chunks) == 2000
    assert any("bold" in c for c in chunks)
    assert all(len(c) <= 4000 for c in chunks)


def test_no_empty_chunks():
    html = "<div><p>" + "word " * 1000 + "</p><p>" + "word " * 1000 + "</p></div>"
    chunks = chunk_and_strip_html(html, 4000)
    assert all(c.strip() for c in chunks)


def test_short_page_is_one_chunk():
    html = "<html><body><p>Jane Doe</p><a href='/about'>about</a></body></html>"
    assert chunk_and_strip_html(html, 4000) == ["Jane Doe about\n\nLinks: /about"]


class _Resp:
    def __init__(self, status, text):
        self.status_code = status
        self.text = text

    def raise_for_status(self):
        if self.status_code >= 400:
            raise requests.HTTPError(f"{self.status_code} error")


def test_scrape_retries_then_succeeds(monkeypatch):
    responses = [requests.ConnectionError("reset"), _Resp(500, "bee error"), _Resp(200, "<p>ok</p>")]

    def fake_get(url, params=None, timeout=None):
        assert timeout is not None
        r = responses.pop(0)
        if isinstance(r, Exception):
            raise r
        return r

    monkeypatch.setenv("SCRAPINGBEE_API_KEY", "test")
    monkeypatch.setattr(link_scraping.requests, "get", fake_get)
    assert link_scraping.scrape_text("https://example.com", retries=2) == "<p>ok</p>"


def test_scrape_error_page_raises_and_is_not_cached(monkeypatch):
    responses = [_Resp(500, "bee error"), _Resp(200, "<p>ok</p>")]
    monkeypatch.setenv("SCRAPINGBEE_API_KEY", "test")
    monkeypatch.setattr(link_scraping.requests, "get", lambda url, params=None, timeout=None: responses.pop(0))

    with pytest.raises(requests.HTTPError):
        link_scraping.scrape_text("https://example.com/x", retries=0)
    assert link_scraping.scrape_text("https://example.com/x", retries=0) == "<p>ok</p>"
