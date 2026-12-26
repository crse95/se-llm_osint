"""Persistent cache for API calls, shared between runs.

Results are stored as JSON in one SQLite database. The default location is
`$LLM_OSINT_CACHE_DIR`, else `$XDG_CACHE_HOME/llm_osint`, else `~/.cache/llm_osint`,
so every run reuses the same cache whatever the working directory is.

Each cached function has its own namespace and time-to-live (TTL). The key holds the
function's `str`, `int`, `float`, `bool` and `None` arguments, lists and dicts of them,
and the name and settings of LLM model arguments. Other arguments (for example `self`)
are not part of the key. Exceptions and values that are not JSON are never cached.

Maintenance:
    python -m llm_osint.cache_utils stats
    python -m llm_osint.cache_utils prune            # delete expired entries
    python -m llm_osint.cache_utils clear [NAME]     # delete all entries, or one namespace
"""

from collections import Counter
from contextlib import closing
from typing import Callable, Optional
import functools
import hashlib
import json
import os
import sqlite3
import threading
import time

# Bump to make all old entries unreachable after an incompatible change.
CACHE_VERSION = 2

DAY = 24 * 60 * 60

# Model settings that change the output, so they are part of the cache key.
_MODEL_KEY_ATTRS = ("model_name", "model", "reasoning_effort", "temperature", "max_tokens")


def _default_cache_dir() -> str:
    if os.environ.get("LLM_OSINT_CACHE_DIR"):
        return os.environ["LLM_OSINT_CACHE_DIR"]
    base = os.environ.get("XDG_CACHE_HOME") or os.path.join(os.path.expanduser("~"), ".cache")
    return os.path.join(base, "llm_osint")


cache_options = dict(cache=True, cache_dir=_default_cache_dir())

stats = Counter()
_stats_lock = threading.Lock()
_initialized = set()
_init_lock = threading.Lock()

_SCHEMA = """
CREATE TABLE IF NOT EXISTS cache (
    namespace TEXT NOT NULL,
    key TEXT NOT NULL,
    value TEXT NOT NULL,
    created REAL NOT NULL,
    expires REAL,
    PRIMARY KEY (namespace, key)
);
CREATE INDEX IF NOT EXISTS cache_expires ON cache (expires);
"""

_schemas = [_SCHEMA]


def register_schema(sql: str) -> None:
    """Add tables that other modules keep in the cache database."""
    with _init_lock:
        _schemas.append(sql)
        _initialized.clear()


def _now() -> float:
    return time.time()


def db_path() -> str:
    return os.path.join(cache_options["cache_dir"], "cache.sqlite3")


def connect() -> sqlite3.Connection:
    """Open the cache database. Safe to call from many threads and processes."""
    path = db_path()
    os.makedirs(os.path.dirname(path), exist_ok=True)
    conn = sqlite3.connect(path, timeout=30)
    if path not in _initialized:
        with _init_lock:
            if path not in _initialized:
                conn.execute("PRAGMA journal_mode=WAL")
                for sql in _schemas:
                    conn.executescript(sql)
                conn.commit()
                _initialized.add(path)
    return conn


def _key_part(arg):
    if arg is None or isinstance(arg, (str, int, float, bool)):
        return arg
    if isinstance(arg, (list, tuple)):
        return [_key_part(a) for a in arg]
    if isinstance(arg, dict):
        return {str(k): _key_part(v) for k, v in sorted(arg.items(), key=lambda kv: str(kv[0]))}
    if hasattr(arg, "invoke") and any(hasattr(arg, a) for a in _MODEL_KEY_ATTRS):
        settings = {a: getattr(arg, a) for a in _MODEL_KEY_ATTRS if hasattr(arg, a)}
        # The Mistral client has no reasoning_effort field; it is in model_kwargs.
        # An empty dict is left out, so existing cache keys stay valid.
        if getattr(arg, "model_kwargs", None):
            settings["model_kwargs"] = arg.model_kwargs
        return {"__model__": type(arg).__name__, **{k: _key_part(v) for k, v in settings.items()}}
    return _SKIP


_SKIP = object()


def _cache_key(func: Callable, args: tuple, kwargs: dict) -> str:
    key_args = [p for p in (_key_part(a) for a in args) if p is not _SKIP]
    key_kwargs = {k: p for k, p in ((k, _key_part(v)) for k, v in sorted(kwargs.items())) if p is not _SKIP}
    payload = json.dumps([CACHE_VERSION, key_args, key_kwargs], sort_keys=True, default=str)
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()


def _count(namespace: str, event: str) -> None:
    with _stats_lock:
        stats[(namespace, event)] += 1


def get(namespace: str, key: str):
    """Return (True, value) for a live entry, else (False, None)."""
    with closing(connect()) as conn:
        row = conn.execute(
            "SELECT value FROM cache WHERE namespace = ? AND key = ? AND (expires IS NULL OR expires > ?)",
            (namespace, key, _now()),
        ).fetchone()
    if row is None:
        return False, None
    return True, json.loads(row[0])


def put(namespace: str, key: str, value, ttl: Optional[float] = None) -> bool:
    """Store a JSON value. Returns False (and stores nothing) if it is not JSON."""
    try:
        encoded = json.dumps(value)
    except (TypeError, ValueError):
        return False
    now = _now()
    with closing(connect()) as conn, conn:
        conn.execute(
            "INSERT OR REPLACE INTO cache (namespace, key, value, created, expires) VALUES (?, ?, ?, ?, ?)",
            (namespace, key, encoded, now, now + ttl if ttl else None),
        )
    return True


def cache_func(func: Optional[Callable] = None, *, ttl: Optional[float] = None, namespace: Optional[str] = None):
    """Cache a function's JSON result in the persistent cache.

    Use as `@cache_func` (no expiry) or `@cache_func(ttl=7 * DAY)`.
    """

    def decorate(f: Callable) -> Callable:
        name = namespace or f"{f.__module__}.{f.__qualname__}"

        @functools.wraps(f)
        def wrap(*args, **kwargs):
            if not cache_options["cache"]:
                return f(*args, **kwargs)
            key = _cache_key(f, args, kwargs)
            found, value = get(name, key)
            if found:
                _count(name, "hit")
                return value
            _count(name, "miss")
            result = f(*args, **kwargs)
            if not put(name, key, result, ttl):
                _count(name, "not_cacheable")
            return result

        wrap.cache_namespace = name
        return wrap

    if func is not None:
        return decorate(func)
    return decorate


def format_stats() -> str:
    """Hits and misses of this process, by namespace."""
    with _stats_lock:
        names = sorted({name for name, _ in stats})
        lines = [f"{n}: {stats[(n, 'hit')]} hits, {stats[(n, 'miss')]} misses" for n in names]
    return "\n".join(lines) or "no cache use"


def prune() -> int:
    with closing(connect()) as conn, conn:
        return conn.execute("DELETE FROM cache WHERE expires IS NOT NULL AND expires <= ?", (_now(),)).rowcount


def clear(namespace: Optional[str] = None) -> int:
    with closing(connect()) as conn, conn:
        if namespace is None:
            return conn.execute("DELETE FROM cache").rowcount
        return conn.execute("DELETE FROM cache WHERE namespace = ?", (namespace,)).rowcount


def summary() -> str:
    """Entries and size by namespace, from the database."""
    with closing(connect()) as conn:
        rows = conn.execute(
            "SELECT namespace, COUNT(*), SUM(LENGTH(value)), SUM(expires IS NOT NULL AND expires <= ?) "
            "FROM cache GROUP BY namespace ORDER BY namespace",
            (_now(),),
        ).fetchall()
    lines = [f"{db_path()} ({os.path.getsize(db_path()) / 1e6:.1f} MB)"]
    lines += [f"{ns}: {n} entries, {size / 1e6:.1f} MB, {expired} expired" for ns, n, size, expired in rows]
    return "\n".join(lines)


if __name__ == "__main__":
    import argparse

    parser = argparse.ArgumentParser(description="Manage the llm_osint cache.")
    parser.add_argument("command", choices=["stats", "prune", "clear"])
    parser.add_argument("namespace", nargs="?", help="for clear: delete only this namespace")
    cli_args = parser.parse_args()
    if cli_args.command == "stats":
        print(summary())
    elif cli_args.command == "prune":
        print(f"deleted {prune()} expired entries")
    else:
        print(f"deleted {clear(cli_args.namespace)} entries")
