"""Passage store: page text with its source URL, for retrieval with citations.

`read_link` puts the text of each page it reads in a `PassageStore`, split into
short passages. A run saves them in the cache database, by subject. `--ask` then
embeds the question, finds the most similar passages and gives them to the model
with their URLs, so the answer can quote and cite page text that is not in the
extracted facts.

Vectors are stored as float32 BLOBs in SQLite and searched with a full scan in
pure Python. This is fast enough for tens of thousands of passages and needs no
vector database.
"""

from array import array
from contextlib import closing
from dataclasses import dataclass
from typing import Iterable, List, Optional, Tuple
import hashlib
import heapq
import math
import threading

from llm_osint import cache_utils
from llm_osint.link_scraping import chunk_markdown

# Passages are shorter than the extraction chunks, so a match is specific.
PASSAGE_SIZE = 1200
MIN_PASSAGE_CHARS = 80
EMBED_BATCH = 256


@dataclass(frozen=True)
class Passage:
    url: str
    text: str


class PassageStore:
    """Thread-safe collection of passages, shared by all web agents of a run."""

    def __init__(self):
        self._passages = {}
        self._lock = threading.Lock()

    def add_page(self, url: str, chunks: Iterable[str]) -> None:
        new = split_passages(url, chunks)
        with self._lock:
            for p in new:
                self._passages.setdefault((p.url, _hash(p.text)), p)

    def all(self) -> List[Passage]:
        with self._lock:
            return list(self._passages.values())


def split_passages(url: str, chunks: Iterable[str], size: int = PASSAGE_SIZE) -> List[Passage]:
    out = []
    for chunk in chunks:
        for text in chunk_markdown(chunk, size):
            if len(text) >= MIN_PASSAGE_CHARS:
                out.append(Passage(url, text))
    return out


def _hash(text: str) -> str:
    return hashlib.sha256(" ".join(text.split()).encode("utf-8")).hexdigest()


def _norm_subject(subject: str) -> str:
    return " ".join(subject.casefold().split())


cache_utils.register_schema("""
CREATE TABLE IF NOT EXISTS passages (
    subject TEXT NOT NULL,
    url TEXT NOT NULL,
    text_hash TEXT NOT NULL,
    text TEXT NOT NULL,
    embedding BLOB,
    embedding_model TEXT,
    first_seen REAL NOT NULL,
    PRIMARY KEY (subject, url, text_hash)
);
""")


def save_passages(subject: str, passages: Iterable[Passage]) -> int:
    """Add passages to the stored passages of `subject`. Returns the number of new ones."""
    subject = _norm_subject(subject)
    now = cache_utils._now()
    with closing(cache_utils.connect()) as conn, conn:
        before = conn.total_changes
        conn.executemany(
            "INSERT OR IGNORE INTO passages (subject, url, text_hash, text, first_seen) VALUES (?, ?, ?, ?, ?)",
            [(subject, p.url, _hash(p.text), p.text, now) for p in passages],
        )
        return conn.total_changes - before


def count(subject: str) -> int:
    with closing(cache_utils.connect()) as conn:
        return conn.execute("SELECT COUNT(*) FROM passages WHERE subject = ?", (_norm_subject(subject),)).fetchone()[0]


def _model_name(embedder) -> str:
    return str(getattr(embedder, "model", None) or type(embedder).__name__)


def _to_blob(vector: List[float]) -> bytes:
    norm = math.sqrt(sum(x * x for x in vector)) or 1.0
    return array("f", (x / norm for x in vector)).tobytes()


def _from_blob(blob: bytes) -> array:
    vec = array("f")
    vec.frombytes(blob)
    return vec


def embed_missing(subject: str, embedder) -> int:
    """Embed the passages of `subject` that have no vector from this embedding model.
    Returns the number of passages embedded."""
    subject = _norm_subject(subject)
    model = _model_name(embedder)
    with closing(cache_utils.connect()) as conn:
        rows = conn.execute(
            "SELECT url, text_hash, text FROM passages WHERE subject = ? AND embedding_model IS NOT ?",
            (subject, model),
        ).fetchall()
    for start in range(0, len(rows), EMBED_BATCH):
        batch = rows[start : start + EMBED_BATCH]
        vectors = embedder.embed_documents([text for _, _, text in batch])
        with closing(cache_utils.connect()) as conn, conn:
            conn.executemany(
                "UPDATE passages SET embedding = ?, embedding_model = ? WHERE subject = ? AND url = ? AND text_hash = ?",
                [(_to_blob(v), model, subject, url, h) for (url, h, _), v in zip(batch, vectors)],
            )
    return len(rows)


def search(subject: str, query: str, embedder, k: int = 12, max_per_url: int = 3) -> List[Tuple[float, Passage]]:
    """The `k` passages of `subject` most similar to `query` (cosine), best first.
    At most `max_per_url` passages come from one page, so the answer sees more sources."""
    if k <= 0:
        return []
    embed_missing(subject, embedder)
    query_vec = _from_blob(_to_blob(embedder.embed_query(query)))
    with closing(cache_utils.connect()) as conn:
        rows = conn.execute(
            "SELECT url, text, embedding FROM passages WHERE subject = ? AND embedding_model = ?",
            (_norm_subject(subject), _model_name(embedder)),
        ).fetchall()
    scored = ((sum(a * b for a, b in zip(query_vec, _from_blob(blob))), url, text) for url, text, blob in rows)
    results = []
    per_url = {}
    for score, url, text in heapq.nlargest(k * max(max_per_url, 1) * 4, scored, key=lambda r: r[0]):
        if per_url.get(url, 0) >= max_per_url:
            continue
        per_url[url] = per_url.get(url, 0) + 1
        results.append((score, Passage(url, text)))
        if len(results) == k:
            break
    return results


def format_passages(results: List[Tuple[float, Passage]], max_chars: Optional[int] = None) -> str:
    """Numbered passages with their source URL, for the --ask prompt."""
    parts = []
    for i, (_, p) in enumerate(results, 1):
        text = p.text if max_chars is None else p.text[:max_chars]
        parts.append(f"[{i}] Source: {p.url}\n{text}")
    return "\n\n".join(parts) or "(no passages)"
