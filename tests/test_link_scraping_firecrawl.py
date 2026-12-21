import pytest
import requests

from llm_osint import cache_utils, link_scraping


@pytest.fixture(autouse=True)
def tmp_cache(monkeypatch, tmp_path):
    monkeypatch.setitem(cache_utils.cache_options, "cache", True)
    monkeypatch.setitem(cache_utils.cache_options, "cache_dir", str(tmp_path))


class _Resp:
    def __init__(self, status, payload):
        self.status_code = status
        self._payload = payload

    @property
    def text(self):
        return self._payload if isinstance(self._payload, str) else None

    def json(self):
        return self._payload

    def raise_for_status(self):
        if self.status_code >= 400:
            raise requests.HTTPError(f"{self.status_code} error")


def test_firecrawl_posts_bearer_and_returns_html(monkeypatch):
    monkeypatch.setenv("LLM_OSINT_SCRAPE_PROVIDER", "firecrawl")
    monkeypatch.setenv("FIRECRAWL_API_KEY", "fc-test-key")
    calls = []

    def fake_post(url, headers=None, json=None, timeout=None):
        calls.append((url, headers, json, timeout))
        return _Resp(200, {"success": True, "data": {"html": "<p>ok</p>"}})

    monkeypatch.setattr(link_scraping.requests, "post", fake_post)

    assert link_scraping.scrape_text("https://example.com") == "<p>ok</p>"

    url, headers, body, timeout = calls[0]
    assert url == "https://api.firecrawl.dev/v2/scrape"
    assert url == link_scraping.FIRECRAWL_SCRAPE_URL
    assert headers["Authorization"] == "Bearer fc-test-key"
    assert body == {"url": "https://example.com", "formats": ["html"]}
    assert timeout is not None


def test_firecrawl_retries_server_errors(monkeypatch):
    monkeypatch.setenv("LLM_OSINT_SCRAPE_PROVIDER", "firecrawl")
    monkeypatch.setenv("FIRECRAWL_API_KEY", "fc-test-key")
    responses = [_Resp(500, "firecrawl error"), _Resp(200, {"success": True, "data": {"html": "<p>ok</p>"}})]
    monkeypatch.setattr(link_scraping.requests, "post", lambda *a, **k: responses.pop(0))

    assert link_scraping.scrape_text("https://example.com", retries=2) == "<p>ok</p>"


def test_firecrawl_failure_raises_and_is_not_cached(monkeypatch):
    monkeypatch.setenv("LLM_OSINT_SCRAPE_PROVIDER", "firecrawl")
    monkeypatch.setenv("FIRECRAWL_API_KEY", "fc-test-key")
    responses = [
        _Resp(200, {"success": False, "error": "boom"}),
        _Resp(200, {"success": True, "data": {"html": "<p>ok</p>"}}),
    ]
    monkeypatch.setattr(link_scraping.requests, "post", lambda *a, **k: responses.pop(0))

    with pytest.raises(RuntimeError):
        link_scraping.scrape_text("https://example.com/f", retries=2)
    assert link_scraping.scrape_text("https://example.com/f", retries=2) == "<p>ok</p>"


def test_scrapingbee_provider_still_uses_get(monkeypatch):
    monkeypatch.setenv("LLM_OSINT_SCRAPE_PROVIDER", "scrapingbee")
    monkeypatch.setenv("SCRAPINGBEE_API_KEY", "bee-test-key")
    posts = []

    def fake_post(*args, **kwargs):
        posts.append((args, kwargs))
        raise AssertionError("scrapingbee must not POST")

    def fake_get(url, params=None, timeout=None):
        assert timeout is not None
        return _Resp(200, "<p>bee</p>")

    monkeypatch.setattr(link_scraping.requests, "post", fake_post)
    monkeypatch.setattr(link_scraping.requests, "get", fake_get)

    assert link_scraping.scrape_text("https://example.com") == "<p>bee</p>"
    assert posts == []


def test_unknown_scrape_provider_raises(monkeypatch):
    monkeypatch.setenv("LLM_OSINT_SCRAPE_PROVIDER", "zillow")
    with pytest.raises(ValueError):
        link_scraping.scrape_text("https://example.com")
