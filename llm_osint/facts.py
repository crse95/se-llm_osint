"""Structured facts with sources, and a verification pass over them.

`read_link` extracts `Fact`s (field, value, source URL, supporting quote) from each
page and puts them in a `FactStore`. `verify_facts` merges equal values, flags
conflicts and facts that are likely about a different person, and counts the
independent websites that state each claim.
"""

from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field as dataclass_field
from contextlib import closing
from typing import Dict, Iterable, List, Optional
from urllib.parse import urljoin, urlparse
import json
import re
import threading

from llm_osint import cache_utils, llm

LINK_FIELD = "link"

# Second-level labels under a country TLD, e.g. "co.uk", "com.au".
_SECOND_LEVEL = {"co", "com", "org", "net", "ac", "gov", "edu"}

CORROBORATED = "corroborated"
SINGLE_SOURCE = "single-source"
CONFLICT = "conflict"
EXCLUDED = "excluded"

IDENTITY_VALUES = {"match", "mismatch", "unclear"}


@dataclass(frozen=True)
class Fact:
    field: str
    value: str
    source_url: str
    quote: str = ""


@dataclass
class Claim:
    field: str
    value: str
    sources: List[str]
    identity: str = "unclear"
    conflict: bool = False
    note: str = ""

    @property
    def domains(self) -> List[str]:
        return sorted({source_domain(url) for url in self.sources})

    @property
    def status(self) -> str:
        if self.identity == "mismatch":
            return EXCLUDED
        if self.conflict:
            return CONFLICT
        if len(self.domains) >= 2:
            return CORROBORATED
        return SINGLE_SOURCE


class FactStore:
    """Thread-safe collection of facts, shared by all web agents of a run."""

    def __init__(self):
        self._facts: List[Fact] = []
        self._lock = threading.Lock()

    def add(self, facts: Iterable[Fact]) -> None:
        with self._lock:
            self._facts.extend(facts)

    def all(self) -> List[Fact]:
        with self._lock:
            return list(self._facts)


def source_domain(url: str) -> str:
    """Registered domain of a URL, e.g. "https://uk.linkedin.com/in/x" -> "linkedin.com"."""
    host = (urlparse(url).hostname or url).lower()
    labels = host.split(".")
    if len(labels) >= 3 and len(labels[-1]) == 2 and labels[-2] in _SECOND_LEVEL:
        return ".".join(labels[-3:])
    return ".".join(labels[-2:])


def _norm(text: str) -> str:
    return " ".join(text.casefold().split())


def _strip_quote(text: str) -> str:
    return _norm(text).strip(" \"'“”‘’.,;:…")


def extract_json(text: str):
    """Parse the first JSON array or object in an LLM reply (code fences allowed)."""
    text = re.sub(r"```(?:json)?", "", text)
    starts = [i for i in (text.find("["), text.find("{")) if i != -1]
    if not starts:
        raise ValueError("no JSON in reply")
    value, _ = json.JSONDecoder().raw_decode(text[min(starts) :])
    return value


def parse_facts(reply: str, source_url: str, source_text: str) -> List[Fact]:
    """Parse the extraction reply for one chunk of a page.

    A fact is kept only if its quote occurs in `source_text`, so values that the
    model made up are dropped. Relative links are made absolute.
    """
    try:
        items = extract_json(reply)
    except ValueError:
        return []
    if isinstance(items, dict):
        items = items.get("facts", [])
    if not isinstance(items, list):
        return []

    norm_text = _norm(source_text)
    facts = []
    for item in items:
        if not isinstance(item, dict):
            continue
        field = _norm(str(item.get("field", "")))
        value = " ".join(str(item.get("value", "")).split())
        quote = " ".join(str(item.get("quote", "")).split())
        if not field or not value:
            continue
        if field == LINK_FIELD:
            value = urljoin(source_url, value)
            if not value.startswith(("http://", "https://")):
                continue
        elif not quote or _strip_quote(quote) not in norm_text:
            continue
        facts.append(Fact(field=field, value=value, source_url=source_url, quote=quote))
    return facts


def dedupe(facts: Iterable[Fact]) -> List[Fact]:
    seen = set()
    out = []
    for fact in facts:
        key = (fact.field, _norm(fact.value), fact.source_url)
        if key not in seen:
            seen.add(key)
            out.append(fact)
    return out


def format_for_agent(facts: List[Fact], url: str, max_links: int = 20) -> str:
    """Text that `read_link` returns to the web agent."""
    details = [f"- {f.field}: {f.value}" for f in facts if f.field != LINK_FIELD]
    links = [f.value for f in facts if f.field == LINK_FIELD][:max_links]
    if not details and not links:
        return f"No relevant details found on {url}."
    parts = [f"Details from {url}:"] + (details or ["- (none)"])
    if links:
        parts.append("\nLinks: " + " ".join(links))
    return "\n".join(parts)


VERIFY_PROMPT = """
You check facts that were collected from websites about {subject}.
{anchor_text}
Below are values for the field "{field}". Each line has an id, the value, a supporting quote and the websites that state it.

Do these tasks:
1. Group values that mean the same thing (for example "Austin, TX" and "Austin, Texas"). Give each group one clear value.
2. Set "identity" to "mismatch" if the value is likely about a different person with the same name, "match" if it fits {subject}, else "unclear".
3. Set "conflict" to true if the value contradicts another group for a field that can have only one true value (for example current employer, age, birth date, home town). Fields that can have many values (hobbies, projects, friends) do not conflict. Explain a conflict in "note".

Return only JSON in this form:
{{"claims": [{{"value": "...", "fact_ids": [1, 2], "identity": "match", "conflict": false, "note": ""}}]}}

Every id must be in exactly one group.

Values:
{values}
"""


def _ask(prompt: str, model: llm.LLMModel) -> str:
    return llm.invoke_cached(prompt, model)


@dataclass
class _Entry:
    value: str
    sources: List[str] = dataclass_field(default_factory=list)
    quote: str = ""


def _verify_field(subject: str, anchor: str, field: str, entries: List[_Entry], model: llm.LLMModel) -> List[Claim]:
    lines = []
    for i, entry in enumerate(entries, 1):
        domains = ", ".join(sorted({source_domain(url) for url in entry.sources}))
        lines.append(f'[{i}] {entry.value} | quote: "{entry.quote}" | sites: {domains}')
    prompt = VERIFY_PROMPT.format(
        subject=subject,
        anchor_text=f"Known facts about {subject}: {anchor}\n" if anchor else "",
        field=field,
        values="\n".join(lines),
    )

    claims = []
    used = set()
    try:
        reply = extract_json(_ask(prompt, model))
        items = reply.get("claims", []) if isinstance(reply, dict) else reply
        for item in items:
            ids = []
            for i in item.get("fact_ids", []):
                if isinstance(i, int) and 1 <= i <= len(entries) and i not in used:
                    ids.append(i)
            if not ids:
                continue
            used.update(ids)
            sources = sorted({url for i in ids for url in entries[i - 1].sources})
            identity = item.get("identity", "unclear")
            claims.append(
                Claim(
                    field=field,
                    value=str(item.get("value") or entries[ids[0] - 1].value),
                    sources=sources,
                    identity=identity if identity in IDENTITY_VALUES else "unclear",
                    conflict=bool(item.get("conflict", False)),
                    note=str(item.get("note") or ""),
                )
            )
    except Exception as e:
        print(f"Verification of field {field!r} failed: {e}")

    # Values the model left out are kept unverified, never dropped.
    for i, entry in enumerate(entries, 1):
        if i not in used:
            claims.append(Claim(field=field, value=entry.value, sources=sorted(set(entry.sources))))
    return claims


def verify_facts(
    facts: Iterable[Fact],
    subject: str,
    anchor: str = "",
    model: Optional[llm.LLMModel] = None,
    max_workers: int = 4,
    batch_size: int = 150,
) -> List[Claim]:
    """Turn raw facts into verified claims. Links are not claims and are skipped."""
    if model is None:
        model = llm.get_default_llm()

    by_field: Dict[str, Dict[str, _Entry]] = {}
    for fact in facts:
        if fact.field == LINK_FIELD:
            continue
        entries = by_field.setdefault(fact.field, {})
        entry = entries.setdefault(_norm(fact.value), _Entry(value=fact.value, quote=fact.quote))
        if fact.source_url not in entry.sources:
            entry.sources.append(fact.source_url)

    jobs = []
    for field in sorted(by_field):
        entries = list(by_field[field].values())
        for start in range(0, len(entries), batch_size):
            jobs.append((field, entries[start : start + batch_size]))

    with ThreadPoolExecutor(max_workers=max(max_workers, 1)) as pool:
        results = pool.map(lambda job: _verify_field(subject, anchor, job[0], job[1], model), jobs)
    return [claim for claims in results for claim in claims]


_SECTIONS = [
    (CORROBORATED, "Corroborated (2 or more independent websites)"),
    (SINGLE_SOURCE, "Single source"),
    (CONFLICT, "Conflicts"),
    (EXCLUDED, "Excluded (likely a different person)"),
]


def format_report(claims: List[Claim], subject: str) -> str:
    out = [f"# Verified facts about {subject}"]
    for status, title in _SECTIONS:
        section = sorted((c for c in claims if c.status == status), key=lambda c: (c.field, c.value.casefold()))
        out.append(f"\n## {title}\n")
        if not section:
            out.append("- (none)")
        for claim in section:
            note = f" ({claim.note})" if claim.note else ""
            out.append(f"- **{claim.field}**: {claim.value}{note} — sources: {', '.join(claim.sources)}")
    return "\n".join(out) + "\n"


# Facts are also kept in the cache database, by subject, so a later run can reuse them.
cache_utils.register_schema("""
CREATE TABLE IF NOT EXISTS facts (
    subject TEXT NOT NULL,
    field TEXT NOT NULL,
    value TEXT NOT NULL,
    value_norm TEXT NOT NULL,
    source_url TEXT NOT NULL,
    quote TEXT NOT NULL,
    first_seen REAL NOT NULL,
    last_seen REAL NOT NULL,
    PRIMARY KEY (subject, field, value_norm, source_url)
);
CREATE TABLE IF NOT EXISTS runs (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    subject TEXT NOT NULL,
    finished REAL NOT NULL,
    notes TEXT NOT NULL,
    new_facts INTEGER NOT NULL
);
""")


def save_run(subject: str, notes: str, facts: Iterable[Fact]) -> int:
    """Add the facts of a finished run to the stored facts of `subject`.

    Known facts only get a new `last_seen` time. Returns the number of new facts.
    """
    subject = _norm(subject)
    now = cache_utils._now()
    with closing(cache_utils.connect()) as conn, conn:
        before = conn.execute("SELECT COUNT(*) FROM facts WHERE subject = ?", (subject,)).fetchone()[0]
        conn.executemany(
            "INSERT INTO facts (subject, field, value, value_norm, source_url, quote, first_seen, last_seen) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, ?) "
            "ON CONFLICT (subject, field, value_norm, source_url) DO UPDATE SET last_seen = excluded.last_seen",
            [(subject, f.field, f.value, _norm(f.value), f.source_url, f.quote, now, now) for f in facts],
        )
        new = conn.execute("SELECT COUNT(*) FROM facts WHERE subject = ?", (subject,)).fetchone()[0] - before
        conn.execute(
            "INSERT INTO runs (subject, finished, notes, new_facts) VALUES (?, ?, ?, ?)", (subject, now, notes, new)
        )
    return new


def load_facts(subject: str) -> List[Fact]:
    """All stored facts of `subject`, oldest first (so verification batches stay stable)."""
    with closing(cache_utils.connect()) as conn:
        rows = conn.execute(
            "SELECT field, value, source_url, quote FROM facts WHERE subject = ? ORDER BY first_seen, rowid",
            (_norm(subject),),
        ).fetchall()
    return [Fact(*row) for row in rows]


def last_run(subject: str) -> Optional[dict]:
    """The latest run of `subject`: its finish time, agent notes and number of new facts."""
    with closing(cache_utils.connect()) as conn:
        row = conn.execute(
            "SELECT finished, notes, new_facts FROM runs WHERE subject = ? ORDER BY id DESC LIMIT 1",
            (_norm(subject),),
        ).fetchone()
    return None if row is None else dict(finished=row[0], notes=row[1], new_facts=row[2])


# Name and anchor of each subject, so a later session (for example the web UI)
# can verify its facts with the same prompts and cache keys as the run.
cache_utils.register_schema("""
CREATE TABLE IF NOT EXISTS subjects (
    subject TEXT PRIMARY KEY,
    name TEXT NOT NULL,
    anchor TEXT NOT NULL,
    updated REAL NOT NULL
);
""")


def remember_subject(subject: str, name: str, anchor: str = "") -> None:
    with closing(cache_utils.connect()) as conn, conn:
        conn.execute(
            "INSERT OR REPLACE INTO subjects (subject, name, anchor, updated) VALUES (?, ?, ?, ?)",
            (_norm(subject), name, anchor, cache_utils._now()),
        )


def list_subjects() -> List[dict]:
    """Subjects with stored facts, latest run first: subject, name, anchor, facts, last_run."""
    with closing(cache_utils.connect()) as conn:
        rows = conn.execute(
            "SELECT f.subject, s.name, s.anchor, COUNT(*), "
            "(SELECT MAX(finished) FROM runs r WHERE r.subject = f.subject) AS last "
            "FROM facts f LEFT JOIN subjects s ON s.subject = f.subject "
            "GROUP BY f.subject ORDER BY last DESC"
        ).fetchall()
    return [
        dict(subject=subject, name=name or subject, anchor=anchor or "", facts=n, last_run=last)
        for subject, name, anchor, n, last in rows
    ]
