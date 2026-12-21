import pytest

from llm_osint import cache_utils, passages
from llm_osint.passages import Passage

WORDS = ["engineer", "austin", "chess", "guitar"]


@pytest.fixture(autouse=True)
def tmp_cache(monkeypatch, tmp_path):
    monkeypatch.setitem(cache_utils.cache_options, "cache", True)
    monkeypatch.setitem(cache_utils.cache_options, "cache_dir", str(tmp_path))


class _Embedder:
    """Bag-of-words vectors over WORDS."""

    model = "fake-embed"

    def __init__(self):
        self.documents = 0

    def _vec(self, text):
        return [float(text.lower().count(w)) + 0.01 for w in WORDS]

    def embed_documents(self, texts):
        self.documents += len(texts)
        return [self._vec(t) for t in texts]

    def embed_query(self, text):
        return self._vec(text)


def _p(url, word):
    return Passage(url, f"Jane Doe likes {word}. " + "Filler text for the passage. " * 3)


def test_store_splits_and_dedupes_pages():
    store = passages.PassageStore()
    store.add_page("https://a.com", ["short", "x " * 700])
    store.add_page("https://a.com", ["x " * 700])
    assert all(p.url == "https://a.com" for p in store.all())
    assert all(len(p.text) <= passages.PASSAGE_SIZE for p in store.all())
    assert len(store.all()) == 2  # "short" is dropped, the repeated page adds nothing


def test_search_returns_similar_passages_with_urls():
    saved = passages.save_passages("Jane Doe", [_p("https://a.com", "chess"), _p("https://b.com", "guitar")])
    assert saved == 2
    assert passages.save_passages("jane  doe", [_p("https://a.com", "chess")]) == 0
    embedder = _Embedder()

    results = passages.search("Jane Doe", "Does she play chess?", embedder, k=1)

    assert [p.url for _, p in results] == ["https://a.com"]
    assert passages.format_passages(results).startswith("[1] Source: https://a.com\nJane Doe likes chess.")
    passages.search("Jane Doe", "guitar", embedder, k=1)
    assert embedder.documents == 2  # vectors are stored, not computed again


def test_search_limits_passages_per_url():
    passages.save_passages("s", [_p("https://a.com", "chess " * i) for i in range(1, 5)] + [_p("https://b.com", "x")])
    results = passages.search("s", "chess", _Embedder(), k=3, max_per_url=2)
    assert [p.url for _, p in results] == ["https://a.com", "https://a.com", "https://b.com"]


def test_new_embedding_model_reembeds():
    passages.save_passages("s", [_p("https://a.com", "chess")])
    passages.search("s", "chess", _Embedder())
    other = _Embedder()
    other.model = "other-embed"
    assert passages.search("s", "chess", other)
    assert other.documents == 1
