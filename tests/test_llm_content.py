import pytest

from llm_osint import cache_utils, llm, llm_map_reduce


@pytest.fixture(autouse=True)
def no_cache(monkeypatch, tmp_path):
    monkeypatch.setitem(cache_utils.cache_options, "cache", False)
    monkeypatch.setitem(cache_utils.cache_options, "cache_dir", str(tmp_path))


def test_content_to_text_passthrough_for_strings():
    assert llm.content_to_text("hello") == "hello"


def test_content_to_text_flattens_chunk_list():
    content = [
        {"type": "thinking", "thinking": "hmm"},
        {"type": "text", "text": "hello "},
        {"type": "text", "text": "world"},
    ]
    assert llm.content_to_text(content) == "hello \nworld"


def test_content_to_text_falls_back_to_str():
    assert llm.content_to_text(123) == "123"


class _Msg:
    def __init__(self, content):
        self.content = content


class _Model:
    """Looks like a chat model: has invoke() and model settings."""

    model_name = "fake-model"

    def __init__(self, content):
        self.content = content

    def invoke(self, prompt):
        return _Msg(self.content)


def test_map_flattens_list_content():
    model = _Model([{"type": "text", "text": "mapped"}])
    assert llm_map_reduce.map("sum {text}", "abc", model) == "mapped"


def test_reduce_flattens_list_content():
    model = _Model([{"type": "text", "text": "reduced"}])
    assert llm_map_reduce.reduce("join {texts}", ["a", "b"], model) == "reduced"


def test_invoke_cached_flattens_list_content():
    model = _Model(
        [
            {"type": "thinking", "thinking": "verifying"},
            {"type": "text", "text": "flat answer"},
        ]
    )
    assert llm.invoke_cached("verify this", model) == "flat answer"
