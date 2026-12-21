import json

import pytest

from llm_osint import cache_utils, facts
from llm_osint.facts import Claim, Fact


@pytest.fixture(autouse=True)
def no_cache(monkeypatch, tmp_path):
    monkeypatch.setitem(cache_utils.cache_options, "cache", False)
    monkeypatch.setitem(cache_utils.cache_options, "cache_dir", str(tmp_path))


class _Msg:
    def __init__(self, content):
        self.content = content


class _Model:
    def __init__(self, reply):
        self.reply = reply
        self.prompts = []

    def invoke(self, prompt):
        self.prompts.append(prompt)
        reply = self.reply(prompt) if callable(self.reply) else self.reply
        if isinstance(reply, Exception):
            raise reply
        return _Msg(reply)


PAGE = "Jane Doe is a Machine Learning Engineer at Acme. She lives in Austin, Texas."


def test_source_domain():
    assert facts.source_domain("https://www.linkedin.com/in/x") == "linkedin.com"
    assert facts.source_domain("https://uk.linkedin.com/in/x") == "linkedin.com"
    assert facts.source_domain("https://news.bbc.co.uk/a") == "bbc.co.uk"


def test_extract_json_with_fences_and_prose():
    assert facts.extract_json('Here:\n```json\n[{"a": 1}]\n```') == [{"a": 1}]
    with pytest.raises(ValueError):
        facts.extract_json("nothing here")


def test_parse_facts_keeps_only_quoted_facts():
    reply = json.dumps(
        [
            {"field": "Job Title", "value": "ML Engineer", "quote": "a Machine Learning Engineer at Acme."},
            {"field": "age", "value": "31", "quote": "Jane is 31 years old"},  # not in text: made up
            {"field": "location", "value": "Austin, TX", "quote": ""},  # no quote
            {"field": "link", "value": "/about", "quote": ""},
            {"field": "link", "value": "mailto:x@y.z", "quote": ""},
            "junk",
        ]
    )
    out = facts.parse_facts(reply, "https://example.com/jane", PAGE)
    assert out == [
        Fact("job title", "ML Engineer", "https://example.com/jane", "a Machine Learning Engineer at Acme."),
        Fact("link", "https://example.com/about", "https://example.com/jane", ""),
    ]


def test_parse_facts_bad_reply():
    assert facts.parse_facts("I could not find anything", "https://e.com", PAGE) == []
    assert facts.parse_facts('{"facts": [{"field": "name", "value": "Jane Doe", "quote": "Jane Doe"}]}', "u", PAGE) == [
        Fact("name", "Jane Doe", "u", "Jane Doe")
    ]


def test_dedupe_and_format_for_agent():
    f = [
        Fact("name", "Jane Doe", "u"),
        Fact("name", "jane  doe", "u"),
        Fact("link", "https://a.com", "u"),
    ]
    deduped = facts.dedupe(f)
    assert len(deduped) == 2
    text = facts.format_for_agent(deduped, "u")
    assert "- name: Jane Doe" in text
    assert "Links: https://a.com" in text
    assert facts.format_for_agent([], "u") == "No relevant details found on u."


def test_fact_store_threadsafe_collects():
    store = facts.FactStore()
    store.add([Fact("a", "1", "u")])
    store.add([Fact("b", "2", "u")])
    assert [f.field for f in store.all()] == ["a", "b"]


def test_claim_status():
    assert Claim("f", "v", ["https://a.com/1", "https://www.a.com/2"]).status == facts.SINGLE_SOURCE
    assert Claim("f", "v", ["https://a.com/1", "https://b.org/2"]).status == facts.CORROBORATED
    assert Claim("f", "v", ["https://a.com", "https://b.org"], conflict=True).status == facts.CONFLICT
    assert Claim("f", "v", ["https://a.com", "https://b.org"], identity="mismatch").status == facts.EXCLUDED


def test_verify_groups_values_and_counts_domains():
    raw = [
        Fact("location", "Austin, TX", "https://linkedin.com/in/jane", "Austin, TX"),
        Fact("location", "Austin, Texas", "https://janedoe.dev/about", "Austin, Texas"),
        Fact("location", "Dallas", "https://people-finder.com/jd", "Dallas"),
        Fact("link", "https://x.com", "https://janedoe.dev"),
    ]
    reply = json.dumps(
        {
            "claims": [
                {"value": "Austin, Texas", "fact_ids": [1, 2], "identity": "match", "conflict": False},
                {"value": "Dallas", "fact_ids": [3], "identity": "mismatch", "conflict": True, "note": "other Jane"},
            ]
        }
    )
    model = _Model(reply)
    claims = facts.verify_facts(raw, subject="Jane Doe", anchor="ML engineer", model=model)

    assert len(model.prompts) == 1  # links are not verified
    assert "Known facts about Jane Doe: ML engineer" in model.prompts[0]
    austin, dallas = claims
    assert austin.value == "Austin, Texas"
    assert austin.status == facts.CORROBORATED
    assert austin.sources == ["https://janedoe.dev/about", "https://linkedin.com/in/jane"]
    assert dallas.status == facts.EXCLUDED


def test_verify_keeps_values_the_model_leaves_out_or_invents():
    raw = [Fact("hobby", "chess", "https://a.com", "chess"), Fact("hobby", "golf", "https://b.com", "golf")]
    reply = json.dumps({"claims": [{"value": "chess", "fact_ids": [1, 99, "x"], "identity": "bogus"}]})
    claims = facts.verify_facts(raw, subject="Jane", model=_Model(reply))
    assert [(c.value, c.identity, c.sources) for c in claims] == [
        ("chess", "unclear", ["https://a.com"]),
        ("golf", "unclear", ["https://b.com"]),
    ]


def test_verify_survives_model_failure():
    raw = [Fact("hobby", "chess", "https://a.com", "chess")]
    claims = facts.verify_facts(raw, subject="Jane", model=_Model(RuntimeError("down")))
    assert [(c.value, c.status) for c in claims] == [("chess", facts.SINGLE_SOURCE)]


def test_verify_batches_large_fields():
    raw = [Fact("project", f"p{i}", f"https://s{i}.com", f"p{i}") for i in range(5)]
    model = _Model("[]")
    claims = facts.verify_facts(raw, subject="Jane", model=model, batch_size=2)
    assert len(model.prompts) == 3
    assert len(claims) == 5


def test_format_report_sections():
    claims = [
        Claim("job", "Engineer", ["https://a.com", "https://b.com"]),
        Claim("age", "31", ["https://a.com"]),
        Claim("age", "45", ["https://c.com"], conflict=True, note="sources disagree"),
        Claim("town", "Dallas", ["https://d.com"], identity="mismatch"),
    ]
    report = facts.format_report(claims, "Jane Doe")
    corroborated, single, conflicts, excluded = report.split("\n## ")[1:]
    assert "**job**: Engineer — sources: https://a.com, https://b.com" in corroborated
    assert "**age**: 31" in single
    assert "**age**: 45 (sources disagree)" in conflicts
    assert "**town**: Dallas" in excluded
