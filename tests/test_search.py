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


def test_default_provider_is_serper(monkeypatch):
    monkeypatch.delenv("LLM_OSINT_SEARCH_PROVIDER", raising=False)
    monkeypatch.setenv("SERPER_API_KEY", "s-test")
    tool = search.get_search_tool()
    assert isinstance(tool.func.__self__, search.GoogleSerperSearchWrapper)


def test_keenable_provider_formats_results(monkeypatch):
    calls = []

    def fake_post(url, headers=None, json=None, timeout=None):
        calls.append((url, headers, json))
        return _Resp({"results": [{"title": "Jane Doe", "url": "https://example.com/jane", "snippet": "Jane\nDoe bio"}]})

    monkeypatch.setenv("KEENABLE_API_KEY", "k-test")
    monkeypatch.setenv("LLM_OSINT_SEARCH_PROVIDER", "keenable")
    monkeypatch.setattr(search.requests, "post", fake_post)

    out = search.get_search_tool(k=3).func('"Jane Doe" site:example.com')

    assert out == "Jane Doe: Jane Doe bio (link https://example.com/jane)"
    url, headers, body = calls[0]
    assert url == search.KEENABLE_SEARCH_URL
    assert headers["X-API-Key"] == "k-test"
    assert body == {"query": '"Jane Doe" site:example.com', "max_results": 3}


def test_keenable_requires_key(monkeypatch):
    monkeypatch.delenv("KEENABLE_API_KEY", raising=False)
    with pytest.raises(ValueError):
        search.get_search_tool(provider="keenable")


def test_unknown_provider(monkeypatch):
    with pytest.raises(ValueError):
        search.get_search_tool(provider="bing")


def _serper(monkeypatch, k=10):
    monkeypatch.setenv("SERPER_API_KEY", "s-test")
    return search.GoogleSerperSearchWrapper(k=k)


def test_serper_answer_box_keeps_organic_results(monkeypatch):
    wrapper = _serper(monkeypatch)
    out = wrapper._parse_results(
        {
            "answerBox": {"answer": "42"},
            "organic": [{"title": "Jane Doe", "snippet": "bio", "link": "https://example.com/jane"}],
        }
    )
    assert "42" in out
    assert "Jane Doe: bio (link https://example.com/jane)" in out


def test_serper_missing_organic(monkeypatch):
    wrapper = _serper(monkeypatch)
    assert wrapper._parse_results({}) == "No good results found"


def test_serper_failure_is_not_cached(monkeypatch):
    monkeypatch.setitem(cache_utils.cache_options, "cache", True)
    wrapper = _serper(monkeypatch)
    calls = []

    def fake_results(self, query, **kwargs):
        calls.append(query)
        if len(calls) == 1:
            raise RuntimeError("503")
        return {"organic": [{"title": "T", "snippet": "S", "link": "https://e.com"}]}

    monkeypatch.setattr(search.GoogleSerperAPIWrapper, "_google_serper_api_results", fake_results)
    assert wrapper.run("jane doe").startswith("Search failed")
    assert wrapper.run("jane doe") == "T: S (link https://e.com)"
    assert wrapper.run("jane doe") == "T: S (link https://e.com)"
    assert len(calls) == 2


def test_keenable_failure_is_not_cached(monkeypatch):
    monkeypatch.setitem(cache_utils.cache_options, "cache", True)
    calls = []

    def fake_post(url, headers=None, json=None, timeout=None):
        calls.append(json)
        if len(calls) == 1:
            raise search.requests.ConnectionError("reset")
        return _Resp({"results": [{"title": "T", "url": "https://e.com", "snippet": "S"}]})

    monkeypatch.setenv("KEENABLE_API_KEY", "k-test")
    monkeypatch.setattr(search.requests, "post", fake_post)
    tool = search.get_search_tool(provider="keenable", k=3)
    assert tool.func("jane").startswith("Search failed")
    assert tool.func("jane") == "T: S (link https://e.com)"
