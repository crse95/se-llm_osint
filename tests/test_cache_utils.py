import pytest

from llm_osint import cache_utils


@pytest.fixture(autouse=True)
def tmp_cache(monkeypatch, tmp_path):
    monkeypatch.setitem(cache_utils.cache_options, "cache", True)
    monkeypatch.setitem(cache_utils.cache_options, "cache_dir", str(tmp_path))


def test_kwargs_are_passed_once():
    @cache_utils.cache_func
    def f(url, retries=2):
        return (url, retries)

    assert f("x", retries=1) == ("x", 1)


def test_keys_do_not_collide_on_punctuation_or_spaces():
    calls = []

    @cache_utils.cache_func
    def g(q):
        calls.append(q)
        return q

    assert [g("john smith"), g("johnsmith"), g("john-smith"), g("c++"), g("c")] == [
        "john smith",
        "johnsmith",
        "john-smith",
        "c++",
        "c",
    ]
    assert len(calls) == 5


def test_repeat_call_is_cached():
    calls = []

    @cache_utils.cache_func
    def h(q, k=1):
        calls.append(q)
        return q * k

    assert h("a", k=2) == "aa"
    assert h("a", k=2) == "aa"
    assert h("a", k=3) == "aaa"
    assert len(calls) == 2


def test_exceptions_are_not_cached():
    calls = []

    @cache_utils.cache_func
    def flaky(q):
        calls.append(q)
        if len(calls) == 1:
            raise RuntimeError("down")
        return "ok"

    with pytest.raises(RuntimeError):
        flaky("q")
    assert flaky("q") == "ok"
