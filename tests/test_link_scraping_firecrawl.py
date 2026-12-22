import pytest
import requests

from llm_osint import cache_utils, link_scraping
from llm_osint.tools import read_link

MARKDOWN = "# Jane Doe\n\n" + "Jane Doe is an engineer. " * 20


@pytest.fixture(autouse=True)
def env(monkeypatch, tmp_path):
    monkeypatch.setitem(cache_utils.cache_options, "cache", True)
    monkeypatch.setitem(cache_utils.cache_options, "cache_dir", str(tmp_path))
    monkeypatch.setenv("LLM_OSINT_FETCHERS", "firecrawl")
    monkeypatch.setenv("FIRECRAWL_API_KEY", "fc-test-key")


class _Resp:
    def __init__(self, status, payload):
        self.status_code = status
        self._payload = payload

    def json(self):
        return self._payload

    def raise_for_status(self):
        if self.status_code >= 400:
            raise requests.HTTPError(f"{self.status_code} error", response=self)


def _ok():
    return _Resp(200, {"success": True, "data": {"markdown": MARKDOWN}})


def test_firecrawl_is_a_fetcher_that_returns_markdown_chunks(monkeypatch):
    calls = []

    def fake_post(url, headers=None, json=None, timeout=None):
        calls.append((url, headers, json, timeout))
        return _ok()

    monkeypatch.setattr(link_scraping.requests, "post", fake_post)

    name, chunks = link_scraping.fetch_page_chunks("https://example.com", 4000)

    assert name == "firecrawl"
    assert "Jane Doe is an engineer." in chunks[0]
    url, headers, body, timeout = calls[0]
    assert url == "https://api.firecrawl.dev/v2/scrape"
    assert headers["Authorization"] == "Bearer fc-test-key"
    assert body == {"url": "https://example.com", "formats": ["markdown"]}
    assert timeout is not None


def test_firecrawl_retries_server_errors(monkeypatch):
    responses = [_Resp(500, {}), _ok()]
    monkeypatch.setattr(link_scraping.requests, "post", lambda *a, **k: responses.pop(0))

    assert link_scraping.fetch_firecrawl("https://example.com", retries=1) == MARKDOWN.strip()


def test_firecrawl_failure_raises_and_is_not_cached(monkeypatch):
    responses = [_Resp(200, {"success": False, "error": "boom"}), _ok()]
    monkeypatch.setattr(link_scraping.requests, "post", lambda *a, **k: responses.pop(0))

    with pytest.raises(RuntimeError, match="boom"):
        link_scraping.fetch_firecrawl("https://example.com/f")
    assert link_scraping.fetch_firecrawl("https://example.com/f") == MARKDOWN.strip()


def test_firecrawl_without_key_falls_back(monkeypatch):
    monkeypatch.delenv("FIRECRAWL_API_KEY")
    monkeypatch.setenv("LLM_OSINT_FETCHERS", "firecrawl,jina")
    monkeypatch.setattr(link_scraping, "fetch_markdown", lambda url: MARKDOWN)

    assert link_scraping.fetch_page_chunks("https://example.com", 4000)[0] == "jina"


def test_read_link_accepts_pdf_with_firecrawl(monkeypatch):
    seen = []

    def fake_fetch(url, size):
        seen.append(url)
        raise RuntimeError("stop here")

    monkeypatch.setattr(link_scraping, "fetch_page_chunks", fake_fetch)
    read_link.ReadLinkWrapper(name="Jane Doe").run("https://example.com/cv.pdf")

    assert seen == ["https://example.com/cv.pdf"]
