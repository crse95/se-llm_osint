import os

import requests
from langchain.utilities import GoogleSerperAPIWrapper
from langchain.agents import Tool

from llm_osint import cache_utils


SEARCH_TTL = 7 * cache_utils.DAY

# Free Serper plans reject advanced-operator queries (quotes, site:, etc.) with a
# 400; strip the operators the free tier disallows so a query still returns results.
_FREE_PLAN_DISALLOWED = '"'


def _sanitize_query(query: str) -> str:
    cleaned = query.translate({ord(c): " " for c in _FREE_PLAN_DISALLOWED})
    return " ".join(cleaned.split()).strip() or query


class GoogleSerperSearchWrapper(GoogleSerperAPIWrapper):
    def run(self, query: str) -> str:
        try:
            return self._cached_run(_sanitize_query(query), self.k)
        except Exception as e:
            # Never let a single failed search kill the whole agent run; hand the
            # agent a readable message so it can reformulate or try another step.
            # The failure is not cached, so the same query can succeed later.
            return f"Search failed for {query!r}: {e}. Try a simpler query without quotes or operators."

    # Search results change; re-run after 7 days.
    @cache_utils.cache_func(ttl=SEARCH_TTL)
    def _cached_run(self, query: str, k: int) -> str:
        # `k` is an argument only so that it is part of the cache key.
        return super().run(query)

    def _parse_results(self, results: dict) -> str:
        snippets = []

        # The answer box is added first, but the organic results are kept too.
        if results.get("answerBox"):
            answer_box = results.get("answerBox", {})
            if answer_box.get("answer"):
                snippets.append(answer_box.get("answer"))
            elif answer_box.get("snippet"):
                snippets.append(answer_box.get("snippet").replace("\n", " "))
            elif answer_box.get("snippetHighlighted"):
                snippets.append(", ".join(answer_box.get("snippetHighlighted")))

        if results.get("knowledgeGraph"):
            kg = results.get("knowledgeGraph", {})
            title = kg.get("title")
            entity_type = kg.get("type")
            if entity_type:
                snippets.append(f"{title}: {entity_type}.")
            description = kg.get("description")
            if description:
                snippets.append(description)
            for attribute, value in kg.get("attributes", {}).items():
                snippets.append(f"{title} {attribute}: {value}.")

        for result in results.get("organic", [])[: self.k]:
            if "snippet" in result:
                snippets.append(f'{result["title"]}: {result["snippet"]} (link {result["link"]})')
            for attribute, value in result.get("attributes", {}).items():
                snippets.append(f'{result["title"]}: {attribute} = {value}.')

        if len(snippets) == 0:
            return "No good results found"

        return "\n\n".join(snippets)


DEFAULT_K = 20

KEENABLE_SEARCH_URL = "https://api.keenable.ai/v1/search"

KAGI_SEARCH_URL = "https://kagi.com/api/v0/search"


@cache_utils.cache_func(ttl=SEARCH_TTL)
def _keenable_fetch(query: str, k: int) -> list:
    resp = requests.post(
        KEENABLE_SEARCH_URL,
        headers={"X-API-Key": os.environ["KEENABLE_API_KEY"], "Content-Type": "application/json"},
        json={"query": query, "max_results": k},
        timeout=30,
    )
    resp.raise_for_status()
    return resp.json().get("results", [])


def _keenable_search(query: str, k: int) -> str:
    try:
        results = _keenable_fetch(query, k)
    except Exception as e:
        # Not cached: _keenable_fetch raised, so the next call tries again.
        return f"Search failed for {query!r}: {e}. Try a simpler query."

    snippets = [
        f'{r.get("title", "")}: {" ".join(r.get("snippet", "").split())} (link {r["url"]})'
        for r in results[:k]
        if r.get("url")
    ]
    if len(snippets) == 0:
        return "No good results found"
    return "\n\n".join(snippets)


class KeenableSearchWrapper:
    """Search with Keenable (https://docs.keenable.ai) instead of Serper.

    Needs KEENABLE_API_KEY. Keenable accepts quotes and site: in queries,
    so no sanitizing is needed.
    """

    def __init__(self, k: int = 10):
        if not os.environ.get("KEENABLE_API_KEY"):
            raise ValueError("KEENABLE_API_KEY is not set")
        self.k = k

    def run(self, query: str) -> str:
        return _keenable_search(query, self.k)


@cache_utils.cache_func(ttl=SEARCH_TTL)
def _kagi_fetch(query: str, k: int) -> list:
    resp = requests.get(
        KAGI_SEARCH_URL,
        headers={"Authorization": f"Bot {os.environ['KAGI_API_KEY']}"},
        params={"q": query, "limit": k},
        timeout=30,
    )
    resp.raise_for_status()
    return resp.json().get("data", [])


def _kagi_search(query: str, k: int) -> str:
    try:
        results = _kagi_fetch(query, k)
    except Exception as e:
        # Not cached: _kagi_fetch raised, so the next call tries again.
        return f"Search failed for {query!r}: {e}. Try a simpler query."

    # t: 0 is a web result; other types (video, news, image) have no usable snippet.
    snippets = [
        f'{r.get("title", "")}: {" ".join(r.get("snippet", "").split())} (link {r["url"]})'
        for r in results[:k]
        if r.get("t") == 0 and r.get("url")
    ]
    if len(snippets) == 0:
        return "No good results found"
    return "\n\n".join(snippets)


class KagiSearchWrapper:
    """Search with the Kagi Search API (https://kagi.com/api).

    Needs KAGI_API_KEY, a Search API token from Kagi (a "Bot" token, not a
    Kite or Fastlane key). Kagi accepts arbitrary queries, so no sanitizing
    is needed.
    """

    def __init__(self, k: int = 10):
        if not os.environ.get("KAGI_API_KEY"):
            raise ValueError("KAGI_API_KEY is not set")
        self.k = k

    def run(self, query: str) -> str:
        return _kagi_search(query, self.k)


@cache_utils.cache_func(ttl=SEARCH_TTL)
def _duckduckgo_fetch(query: str, k: int) -> list:
    from ddgs import DDGS  # lazy: only the duckduckgo provider needs this package

    return DDGS().text(query, max_results=k)


def _duckduckgo_search(query: str, k: int) -> str:
    try:
        results = _duckduckgo_fetch(query, k)
    except Exception as e:
        # Not cached: _duckduckgo_fetch raised, so the next call tries again.
        return f"Search failed for {query!r}: {e}. Try a simpler query."

    snippets = [
        f'{r.get("title", "")}: {" ".join(r.get("body", "").split())} (link {r["href"]})'
        for r in results
        if r.get("href")
    ]
    if len(snippets) == 0:
        return "No good results found"
    return "\n\n".join(snippets[:k])


class DuckDuckGoSearchWrapper:
    """Keyless search via DuckDuckGo (https://pypi.org/project/ddgs).

    No API key needed, but DuckDuckGo rate-limits aggressively; agents making
    rapid back-to-back queries may see failures.
    """

    def __init__(self, k: int = 10):
        self.k = k

    def run(self, query: str) -> str:
        return _duckduckgo_search(query, self.k)


def get_search_tool(provider: str = None, **kwargs) -> Tool:
    """Build the search tool.

    `provider` is "serper" (default), "keenable", "kagi", or "duckduckgo"
    (keyless). When not passed, it is read from the LLM_OSINT_SEARCH_PROVIDER
    env var, falling back to "serper".
    """
    provider = (provider or os.environ.get("LLM_OSINT_SEARCH_PROVIDER") or "serper").lower()
    kwargs.setdefault("k", DEFAULT_K)
    if provider == "keenable":
        search = KeenableSearchWrapper(**kwargs)
    elif provider == "kagi":
        search = KagiSearchWrapper(**kwargs)
    elif provider == "duckduckgo":
        search = DuckDuckGoSearchWrapper(**kwargs)
    elif provider == "serper":
        search = GoogleSerperSearchWrapper(**kwargs)
    else:
        raise ValueError(
            f"Unknown search provider {provider!r}; use 'serper', 'keenable', 'kagi' or 'duckduckgo'"
        )
    return Tool(
        name="search_term",
        func=search.run,
        description="useful for when you need to find information about general things, names, usernames, places, etc. the input should be a search term",
    )
