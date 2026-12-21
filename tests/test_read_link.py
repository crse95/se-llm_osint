import json

import pytest

from llm_osint import cache_utils, facts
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


def test_read_link_records_verified_facts(monkeypatch):
    monkeypatch.setattr(read_link, "scrape_text", lambda url: "<p>Jane Doe is an engineer.</p><a href='/blog'>b</a>")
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


def test_read_link_scrape_failure(monkeypatch):
    def boom(url):
        raise RuntimeError("403")

    monkeypatch.setattr(read_link, "scrape_text", boom)
    store = facts.FactStore()
    out = read_link.get_read_link_tool(name="Jane", model=_Model(), fact_store=store).func("https://x.com")
    assert out.startswith("Could not read")
    assert store.all() == []
