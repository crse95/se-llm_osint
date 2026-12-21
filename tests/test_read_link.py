import json

import pytest

from llm_osint import cache_utils, facts, link_scraping, passages
from llm_osint.tools import read_link


@pytest.fixture(autouse=True)
def no_cache(monkeypatch, tmp_path):
    monkeypatch.setitem(cache_utils.cache_options, "cache", False)
    monkeypatch.setitem(cache_utils.cache_options, "cache_dir", str(tmp_path))


class _Msg:
    def __init__(self, content):
        self.content = content


class _Model:
    def __init__(self):
        self.prompts = []

    def invoke(self, prompt):
        self.prompts.append(prompt)
        return _Msg(
            json.dumps(
                [
                    {"field": "job title", "value": "Engineer", "quote": "Jane Doe is an engineer"},
                    {"field": "age", "value": "99", "quote": "made up"},
                    {"field": "link", "value": "/blog", "quote": ""},
                ]
            )
        )


@pytest.fixture
def scrapingbee_only(monkeypatch):
    monkeypatch.setenv("LLM_OSINT_FETCHERS", "scrapingbee")
    monkeypatch.setenv("SCRAPINGBEE_API_KEY", "test")


def test_read_link_records_verified_facts(monkeypatch, scrapingbee_only):
    monkeypatch.setattr(
        link_scraping, "scrape_text", lambda url: "<p>Jane Doe is an engineer.</p><a href='/blog'>b</a>"
    )
    store = facts.FactStore()
    model = _Model()
    tool = read_link.get_read_link_tool(name="Jane Doe", model=model, fact_store=store)

    out = tool.func(" https://jane.dev/about ")

    assert '{"field": "job title"' in model.prompts[0]  # JSON braces survive both format passes
    assert "Jane Doe is an engineer." in model.prompts[0]
    assert out == "Details from https://jane.dev/about:\n- job title: Engineer\n\nLinks: https://jane.dev/blog"
    assert store.all() == [
        facts.Fact("job title", "Engineer", "https://jane.dev/about", "Jane Doe is an engineer"),
        facts.Fact("link", "https://jane.dev/blog", "https://jane.dev/about", ""),
    ]


def test_read_link_scrape_failure(monkeypatch, scrapingbee_only):
    def boom(url):
        raise RuntimeError("403")

    monkeypatch.setattr(link_scraping, "scrape_text", boom)
    store = facts.FactStore()
    out = read_link.get_read_link_tool(name="Jane", model=_Model(), fact_store=store).func("https://x.com")
    assert out.startswith("Could not read")
    assert store.all() == []


MARKDOWN = (
    "# Jane Doe\n\nJane Doe is an engineer. "
    + "She builds tools for search and data. " * 5
    + "\n\n[Blog](https://jane.dev/blog)"
)


def test_read_link_uses_markdown_and_stores_passages(monkeypatch):
    monkeypatch.setenv("LLM_OSINT_FETCHERS", "jina,scrapingbee")
    monkeypatch.setattr(link_scraping, "fetch_markdown", lambda url: MARKDOWN)
    monkeypatch.setattr(link_scraping, "scrape_text", lambda url: pytest.fail("fallback must not run"))
    store = passages.PassageStore()
    model = _Model()
    out = read_link.get_read_link_tool(name="Jane Doe", model=model, passage_store=store).func(
        "https://jane.dev/cv.pdf"
    )

    assert out.startswith("Details from https://jane.dev/cv.pdf:")  # Jina reads PDFs
    assert "# Jane Doe" in model.prompts[0]
    assert [p.url for p in store.all()] == ["https://jane.dev/cv.pdf"]
    assert "She builds tools" in store.all()[0].text


def test_pdf_is_refused_without_jina(monkeypatch, scrapingbee_only):
    out = read_link.get_read_link_tool(name="Jane", model=_Model()).func("https://x.com/a.PDF")
    assert out == "Cannot read links that end in pdf"
