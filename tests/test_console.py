import io

from llm_osint import cli, console


class _Tool:
    def __init__(self, name, result):
        self.name = name
        self.func = lambda q: result


def _console(level=console.NORMAL):
    return console.Console(stream=io.StringIO(), level=level, color=False)


def test_watch_tool_counts_pages_and_facts():
    ui = _console()
    tool = console.watch_tool(_Tool("read_link", "Details from u:\n- job: x\n- age: 3\n\nLinks: a"), ui)
    tool.func(" https://a.com ")
    failed = console.watch_tool(_Tool("read_link", "Could not read 'u': 403"), ui)
    failed.func("https://b.com")
    assert ui.counts["pages"] == 1 and ui.counts["facts"] == 2 and ui.counts["page_errors"] == 1
    out = ui.stream.getvalue()
    assert "https://a.com (2 facts)" in out and "https://b.com (failed)" in out


def test_watch_tool_search_and_quiet_level():
    ui = _console(console.QUIET)
    console.watch_tool(_Tool("search_term", "results"), ui).func("jane")
    console.watch_tool(_Tool("search_term", "Search failed for 'x': 400"), ui).func("x")
    assert ui.counts["searches"] == 1 and ui.counts["search_errors"] == 1
    assert ui.stream.getvalue() == ""


def test_agent_label_prefix():
    ui = _console()
    token = console.agent_label.set("1.2")
    try:
        console.watch_tool(_Tool("search_term", "r"), ui).func("jane")
    finally:
        console.agent_label.reset(token)
    assert "[1.2] ⌕ search jane" in ui.stream.getvalue()


def test_box_wraps_and_keeps_markdown():
    ui = _console()
    ui.box("Answer", "**Jane** " + "word " * 40 + "\n\n- item")
    lines = ui.stream.getvalue().strip().splitlines()
    assert lines[0].startswith("┌─ Answer ") and lines[-1].startswith("└")
    assert len({len(line) for line in lines}) == 1  # all lines have the same width
    assert any("│ - item" in line for line in lines)


def test_confirm_uses_default_without_terminal(monkeypatch):
    monkeypatch.setattr(console.sys.stdin, "isatty", lambda: False, raising=False)
    assert console.confirm("go?", default=True) is True
    assert console.confirm("go?", default=False) is False


def test_missing_settings(monkeypatch):
    for key in ("OPENAI_API_KEY", "SERPER_API_KEY", "SCRAPINGBEE_API_KEY", "LLM_OSINT_SEARCH_PROVIDER"):
        monkeypatch.delenv(key, raising=False)
    monkeypatch.setenv("LLM_OSINT_FETCHERS", "scrapingbee")
    problems = cli.missing_settings()
    assert len(problems) == 3
    monkeypatch.setenv("OPENAI_API_KEY", "x")
    monkeypatch.setenv("SERPER_API_KEY", "x")
    monkeypatch.setenv("LLM_OSINT_FETCHERS", "jina,scrapingbee")
    assert cli.missing_settings() == []


def test_parser_defaults():
    args = cli.build_parser().parse_args(["Jane Doe", "-q", "-y"])
    assert (args.topics, args.rounds, args.passages, args.quiet, args.yes) == (15, 3, 12, True, True)
