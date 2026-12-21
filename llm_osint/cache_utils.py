from typing import Callable
import functools
import hashlib
import pickle
import tempfile
import os

cache_options = dict(cache=True, cache_dir="cache")


def _cache_key(func: Callable, args: tuple, kwargs: dict) -> str:
    key_args = [arg for arg in args if isinstance(arg, (str, int))]
    key_kwargs = sorted((k, v) for k, v in kwargs.items() if isinstance(v, (str, int)))
    digest = hashlib.sha256(repr((key_args, key_kwargs)).encode("utf-8")).hexdigest()
    return func.__name__ + "_" + digest


def cache_func(func: Callable) -> Callable:
    """
    Basic cache to save $$$ on API calls.

    Caches based on `str` and `int` args only. Exceptions are not cached,
    so a failed call is tried again next time.
    """

    @functools.wraps(func)
    def wrap(*args, **kwargs):
        os.makedirs(cache_options["cache_dir"], exist_ok=True)
        cache_fn = os.path.join(cache_options["cache_dir"], _cache_key(func, args, kwargs))
        if os.path.exists(cache_fn) and cache_options["cache"]:
            with open(cache_fn, "rb") as f:
                return pickle.load(f)
        result = func(*args, **kwargs)
        # Write to a temp file, then rename, so parallel agents never read a partial file.
        with tempfile.NamedTemporaryFile("wb", dir=cache_options["cache_dir"], delete=False) as f:
            pickle.dump(result, f)
        os.replace(f.name, cache_fn)
        return result

    return wrap
