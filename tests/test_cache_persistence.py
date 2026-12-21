import sqlite3

import pytest

from llm_osint import cache_utils, facts, llm
from llm_osint.facts import Fact


@pytest.fixture(autouse=True)
def tmp_cache(monkeypatch, tmp_path):
    monkeypatch.setitem(cache_utils.cache_options, "cache", True)
    monkeypatch.setitem(cache_utils.cache_options, "cache_dir", str(tmp_path))


class _Clock:
    def __init__(self, monkeypatch):
        self.t = 1_000_000.0
        monkeypatch.setattr(cache_utils, "_now", lambda: self.t)


class _Model:
    """Looks like a chat model: has invoke() and model settings."""

    def __init__(self, model_name, reasoning_effort=None):
        self.model_name = model_name
        self.reasoning_effort = reasoning_effort
        self.calls = 0

    def invoke(self, prompt):
        self.calls += 1
        return type("Msg", (), {"content": f"{self.model_name}:{prompt}"})()


def test_default_dir_is_user_cache_not_cwd(monkeypatch, tmp_path):
    monkeypatch.delenv("LLM_OSINT_CACHE_DIR", raising=False)
    monkeypatch.setenv("XDG_CACHE_HOME", str(tmp_path / "xdg"))
    assert cache_utils._default_cache_dir() == str(tmp_path / "xdg" / "llm_osint")
    monkeypatch.setenv("LLM_OSINT_CACHE_DIR", "/data/osint-cache")
    assert cache_utils._default_cache_dir() == "/data/osint-cache"


def test_value_is_stored_in_sqlite_as_json():
    @cache_utils.cache_func
    def f(q):
        return {"q": q, "n": [1, 2]}

    assert f("a") == {"q": "a", "n": [1, 2]}
    with sqlite3.connect(cache_utils.db_path()) as conn:
        rows = conn.execute("SELECT namespace, value FROM cache").fetchall()
    assert rows == [(f.cache_namespace, '{"q": "a", "n": [1, 2]}')]


def test_survives_a_new_session(monkeypatch):
    calls = []

    def make():
        @cache_utils.cache_func(namespace="search")
        def search(q):
            calls.append(q)
            return q.upper()

        return search

    assert make()("jane") == "JANE"
    # A new process: nothing in memory, only the database on disk.
    monkeypatch.setattr(cache_utils, "_initialized", set())
    assert make()("jane") == "JANE"
    assert calls == ["jane"]


def test_ttl_expiry_and_prune(monkeypatch):
    clock = _Clock(monkeypatch)
    calls = []

    @cache_utils.cache_func(ttl=10)
    def f(q):
        calls.append(q)
        return len(calls)

    assert f("x") == 1
    clock.t += 9
    assert f("x") == 1
    clock.t += 2
    assert f("x") == 2  # expired, so called again
    clock.t += 11
    assert cache_utils.prune() == 1


def test_model_settings_are_part_of_the_key():
    a, b, a_high = _Model("gpt-a"), _Model("gpt-b"), _Model("gpt-a", reasoning_effort="high")
    assert llm.invoke_cached("hi", a) == "gpt-a:hi"
    assert llm.invoke_cached("hi", a) == "gpt-a:hi"
    assert llm.invoke_cached("hi", b) == "gpt-b:hi"
    assert llm.invoke_cached("hi", a_high) == "gpt-a:hi"
    assert (a.calls, b.calls, a_high.calls) == (1, 1, 1)


def test_non_json_values_are_returned_but_not_cached():
    calls = []

    @cache_utils.cache_func
    def f(q):
        calls.append(q)
        return {1, 2}

    assert f("x") == {1, 2}
    assert f("x") == {1, 2}
    assert len(calls) == 2


def test_disabled_cache_calls_through():
    cache_utils.cache_options["cache"] = False
    calls = []

    @cache_utils.cache_func
    def f(q):
        calls.append(q)
        return q

    f("x")
    f("x")
    assert len(calls) == 2


def test_stats_and_clear():
    @cache_utils.cache_func(namespace="ns1")
    def f(q):
        return q

    f("a")
    f("a")
    assert "ns1: 1 hits, 1 misses" in cache_utils.format_stats()
    assert "ns1: 1 entries" in cache_utils.summary()
    assert cache_utils.clear("ns1") == 1


def test_facts_accumulate_across_runs(monkeypatch):
    clock = _Clock(monkeypatch)
    assert facts.last_run("Jane Doe") is None

    run1 = [Fact("job", "Engineer", "https://a.com", "q"), Fact("city", "Austin", "https://a.com", "q")]
    assert facts.save_run("Jane Doe", "notes 1", run1) == 2

    clock.t += 100
    run2 = [Fact("job", "engineer", "https://a.com", "q"), Fact("job", "Engineer", "https://b.com", "q")]
    assert facts.save_run("  jane   DOE ", "notes 2", run2) == 1  # same subject, 1 new fact

    assert facts.load_facts("Jane Doe") == run1 + [run2[1]]
    assert facts.last_run("Jane Doe") == {"finished": clock.t, "notes": "notes 2", "new_facts": 1}
    assert facts.load_facts("Someone Else") == []


def test_cache_clear_keeps_stored_facts():
    facts.save_run("Jane", "n", [Fact("job", "Engineer", "https://a.com", "q")])
    cache_utils.clear()
    assert len(facts.load_facts("Jane")) == 1
