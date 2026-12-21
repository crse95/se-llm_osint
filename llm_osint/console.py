"""Terminal output for the llm_osint command: steps, one line per tool call, a
framed answer and a summary table. Standard library only.

Colors are used only on a terminal, and never when NO_COLOR is set.
"""

from typing import Callable, List, Optional, Sequence
import contextvars
import os
import shutil
import sys
import textwrap
import threading
import time

QUIET, NORMAL, VERBOSE = 0, 1, 2


class RunStopped(Exception):
    """The user stopped the run (web UI: Stop button)."""

# Label of the web agent that runs in the current thread, e.g. "3/16".
agent_label = contextvars.ContextVar("agent_label", default="")

_CODES = dict(bold="1", dim="2", red="31", green="32", yellow="33", blue="34", magenta="35", cyan="36")


def _supports_color(stream) -> bool:
    return hasattr(stream, "isatty") and stream.isatty() and "NO_COLOR" not in os.environ


def _width() -> int:
    return max(40, min(shutil.get_terminal_size((100, 20)).columns, 110))


def short(text: str, limit: int) -> str:
    text = " ".join(str(text).split())
    return text if len(text) <= limit else text[: limit - 1] + "…"


class Console:
    def __init__(self, stream=None, level: int = NORMAL, color: Optional[bool] = None):
        self.stream = stream or sys.stdout
        self.level = level
        self.color = _supports_color(self.stream) if color is None else color
        self._lock = threading.Lock()
        self.listeners: List[Callable[[dict], None]] = []
        self.cancelled = threading.Event()
        self.reset()

    def reset(self) -> None:
        """Set the counters and the clock to zero, for a new run."""
        self.counts = dict(searches=0, search_errors=0, pages=0, page_errors=0, facts=0)
        self.started = time.time()
        self.cancelled.clear()

    def check_cancelled(self) -> None:
        """Raise RunStopped if someone asked to stop the run."""
        if self.cancelled.is_set():
            raise RunStopped("The run was stopped.")

    def _emit(self, kind: str, **data) -> None:
        """Send a structured event to the listeners (the web UI uses this)."""
        if self.listeners:
            event = dict(kind=kind, time=round(time.time() - self.started, 1), **data)
            for listener in list(self.listeners):
                listener(event)

    # Styling

    def style(self, text: str, *names: str) -> str:
        if not self.color or not names:
            return text
        codes = ";".join(_CODES[n] for n in names)
        return f"\033[{codes}m{text}\033[0m"

    def _print(self, text: str = "") -> None:
        with self._lock:
            print(text, file=self.stream, flush=True)

    # Messages

    def title(self, text: str) -> None:
        self._emit("title", text=text)
        self._print()
        self._print(self.style(text, "bold"))
        self._print(self.style("─" * min(len(text), _width()), "dim"))

    def step(self, text: str) -> None:
        self._emit("step", text=text)
        self._print()
        self._print(self.style("▸ ", "cyan", "bold") + self.style(text, "bold"))

    def info(self, text: str) -> None:
        self._emit("info", text=text)
        self._print("  " + text)

    def detail(self, text: str) -> None:
        self._emit("detail", text=text)
        if self.level >= NORMAL:
            self._print("  " + self.style(text, "dim"))

    def ok(self, text: str, label: str = "") -> None:
        self._emit("ok", text=text, label=label)
        if label:
            text = f"{self.style(label, 'dim')} {text}"
        self._print("  " + self.style("✓ ", "green") + text)

    def warn(self, text: str) -> None:
        self._emit("warn", text=text)
        self._print("  " + self.style("! " + text, "yellow"))

    def error(self, text: str) -> None:
        self._emit("error", text=text)
        print(self.style("✗ " + text, "red", "bold"), file=sys.stderr, flush=True)

    def bullet_list(self, items: Sequence[str]) -> None:
        self._emit("list", items=list(items))
        for i, item in enumerate(items, 1):
            self._print(f"  {self.style(f'{i:>2}.', 'dim')} {item}")

    # Tool calls

    def tool_event(self, symbol: str, color: str, text: str, kind: str = "tool", **data) -> None:
        label = agent_label.get()
        self._emit(kind, text=text, label=label, **data)
        if self.level < NORMAL:
            return
        prefix = self.style(f"[{label}]", "dim") + " " if label else ""
        self._print(f"    {prefix}{self.style(symbol, color)} {short(text, _width() - 16)}")

    def count(self, key: str, n: int = 1) -> None:
        with self._lock:
            self.counts[key] += n
            counts = dict(self.counts)
        self._emit("counts", counts=counts)

    def elapsed(self) -> str:
        seconds = int(time.time() - self.started)
        return f"{seconds // 60}m {seconds % 60:02d}s" if seconds >= 60 else f"{seconds}s"

    # Blocks

    def table(self, rows: List[Sequence[str]]) -> None:
        self._emit("table", rows=[[str(c) for c in r] for r in rows])
        if not rows:
            return
        widths = [max(len(str(r[i])) for r in rows) for i in range(len(rows[0]))]
        for row in rows:
            cells = [str(c).rjust(w) if isinstance(c, int) else str(c).ljust(w) for c, w in zip(row, widths)]
            self._print(("  " + "  ".join(cells)).rstrip())

    def box(self, title: str, text: str) -> None:
        """Print `text` in a frame. Lines are wrapped; Markdown stays as it is."""
        self._emit("box", title=title, text=text)
        width = _width() - 4
        lines = []
        for line in text.strip().splitlines():
            indent = len(line) - len(line.lstrip())
            wrapped = textwrap.wrap(
                line, width, subsequent_indent=" " * (indent + 2), break_long_words=False, break_on_hyphens=False
            )
            lines.extend(wrapped or [""])
        border = lambda s: self.style(s, "dim")
        head = f"─ {title} "
        self._print()
        self._print(border("┌" + head + "─" * max(width + 2 - len(head), 0) + "┐"))
        for line in lines:
            self._print(border("│ ") + line + " " * max(width - len(line), 0) + border(" │"))
        self._print(border("└" + "─" * (width + 2) + "┘"))


ui = Console()


def confirm(question: str, default: bool = False, input_func: Callable[[str], str] = input) -> bool:
    """Ask a yes/no question. Returns `default` when stdin is not a terminal."""
    if not sys.stdin.isatty():
        return default
    hint = "Y/n" if default else "y/N"
    try:
        answer = input_func(f"  {question} [{hint}] ").strip().lower()
    except EOFError:
        return default
    return default if not answer else answer in ("y", "yes", "j", "ja")


def watch_tool(tool, console: Console = None):
    """Wrap a LangChain tool so that each call prints one line and updates the counters."""
    console = console or ui
    func = tool.func

    def run(query: str) -> str:
        console.check_cancelled()
        if tool.name == "search_term":
            console.tool_event("⌕", "blue", f"search {query.strip()}", kind="search", query=query.strip())
        result = func(query)
        if tool.name == "search_term":
            if result.startswith("Search failed"):
                console.count("search_errors")
                console.tool_event("!", "yellow", f"search failed: {query.strip()}", kind="search_failed")
            else:
                console.count("searches")
        elif tool.name == "read_link":
            url = query.strip()
            if result.startswith(("Could not read", "Cannot read")):
                console.count("page_errors")
                console.tool_event("✗", "red", f"read {url} (failed)", kind="page_failed", url=url)
            else:
                n = sum(1 for line in result.splitlines() if line.startswith("- ") and line != "- (none)")
                console.count("pages")
                console.count("facts", n)
                console.tool_event(
                    "↳", "green", f"read {url} ({n} fact{'' if n == 1 else 's'})", kind="page", url=url, facts=n
                )
        return result

    tool.func = run
    return tool
