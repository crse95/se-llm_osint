import pytest

from llm_osint import cache_utils
from llm_osint.tools import search


class _Resp:
    def __init__(self, payload):
        self._payload = payload

    def raise_for_status(self):
        pass

    def json(self):
        return self._payload


@pytest.fixture(autouse=True)
def no_cache(monkeypatch, tmp_path):
    monkeypatch.setitem(cache_utils.cache_options, "cache", False)
    monkeypatch.setitem(cache_utils.cache_options, "cache_dir", str(tmp_path))


def test_env_routes_to_kagi(monkeypatch):
    monkeypatch.setenv("KAGI_API_KEY", "kagi-test-key")
    monkeypatch.setenv("LLM_OSINT_SEARCH_PROVIDER", "kagi")
    tool = search.get_search_tool(k=5)
    assert isinstance(tool.func.__self__, search.KagiSearchWrapper)


def test_env_routes_to_duckduckgo(monkeypatch):
    monkeypatch.setenv("LLM_OSINT_SEARCH_PROVIDER", "duckduckgo")
    tool = search.get_search_tool(k=5)
    assert isinstance(tool.func.__self__, search.DuckDuckGoSearchWrapper)


def test_kagi_search_formats_web_results(monkeypatch):
    monkeypatch.setenv("KAGI_API_KEY", "kagi-test-key")
    monkeypatch.setenv("LLM_OSINT_SEARCH_PROVIDER", "kagi")
    calls = []

    def fake_get(url, headers=None, params=None, timeout=None):
        calls.append((url, headers, params))
        return _Resp(
            {
                "data": [
                    {"t": 0, "title": "Jane Doe", "snippet": "Jane\nDoe bio", "url": "https://example.com/jane"},
                    {"t": 1, "title": "Video", "snippet": "video", "url": "https://example.com/video"},
                ]
            }
        )

    monkeypatch.setattr(search.requests, "get", fake_get)

    out = search.get_search_tool(k=3).func("jane doe")

    assert out == "Jane Doe: Jane Doe bio (link https://example.com/jane)"
    url, headers, params = calls[0]
    assert url == search.KAGI_SEARCH_URL
    assert headers["Authorization"] == "Bot kagi-test-key"
    assert params == {"q": "jane doe", "limit": 3}


def test_kagi_requires_key(monkeypatch):
    monkeypatch.delenv("KAGI_API_KEY", raising=False)
    with pytest.raises(ValueError):
        search.get_search_tool(provider="kagi")


def test_kagi_failure_is_not_cached(monkeypatch):
    monkeypatch.setitem(cache_utils.cache_options, "cache", True)
    monkeypatch.setenv("KAGI_API_KEY", "kagi-test-key")
    calls = []

    def fake_get(url, headers=None, params=None, timeout=None):
        calls.append(1)
        if len(calls) == 1:
            raise search.requests.ConnectionError("reset")
        return _Resp({"data": [{"t": 0, "title": "T", "snippet": "S", "url": "https://e.com"}]})

    monkeypatch.setattr(search.requests, "get", fake_get)

    tool = search.get_search_tool(provider="kagi", k=3)
    assert tool.func("jane").startswith("Search failed")
    assert tool.func("jane") == "T: S (link https://e.com)"


def test_duckduckgo_search_formats_results(monkeypatch):
    monkeypatch.setenv("LLM_OSINT_SEARCH_PROVIDER", "duckduckgo")
    results = [
        {"title": "Jane Doe", "body": "Jane\nDoe bio", "href": "https://example.com/jane"},
        {"title": "No link", "body": "nothing", "href": ""},
    ]
    monkeypatch.setattr(search, "_duckduckgo_fetch", lambda query, k: results)

    out = search.get_search_tool(k=5).func("jane doe")

    assert out == "Jane Doe: Jane Doe bio (link https://example.com/jane)"


def test_duckduckgo_failure_is_not_cached(monkeypatch):
    monkeypatch.setitem(cache_utils.cache_options, "cache", True)
    monkeypatch.setenv("LLM_OSINT_SEARCH_PROVIDER", "duckduckgo")
    calls = []

    def fake_fetch(query, k):
        calls.append(query)
        if len(calls) == 1:
            raise RuntimeError("rate limited")
        return [{"title": "T", "body": "S", "href": "https://e.com"}]

    monkeypatch.setattr(search, "_duckduckgo_fetch", fake_fetch)

    tool = search.get_search_tool(provider="duckduckgo", k=3)
    assert tool.func("jane").startswith("Search failed")
    assert tool.func("jane") == "T: S (link https://e.com)"


def test_unknown_search_provider_lists_all_options(monkeypatch):
    with pytest.raises(ValueError) as exc:
        search.get_search_tool(provider="bing")
    for name in ("serper", "keenable", "kagi", "duckduckgo"):
        assert name in str(exc.value)
