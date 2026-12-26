"""The llm-osint command: research a person, verify the facts, answer questions.

llm-osint "Jane Doe" --anchor "ML engineer in Austin" --ask "Summarize her career."
python -m llm_osint "Jane Doe" --topics 3 --rounds 1
"""

import argparse
import os
import re
import sys
import time

from llm_osint import cache_utils, console, facts, knowledge_agent, link_scraping, llm, passages, web_agent
from llm_osint.console import ui
from llm_osint.tools.read_link import get_read_link_tool
from llm_osint.tools.search import get_search_tool

SCRAPING_INSTRUCTIONS = """
- name:
- location:
- age:
- job title:
- employer:
- education:
- projects:
- hobbies:
- people they know:
- common activities:
- key dates:
- coworkers:
- friends:
"""

GATHER_PROMPT = """
Learn as much as possible about {name} like their job, hobbies, common daily activites, friends, social media, interests, personality traits, preferences, and aspirations.
"""

KNOWN_FACTS_PROMPT = """
Earlier runs already found these details. Do not spend searches to confirm them again; look for new or missing information first:
{known}
"""

MAX_KNOWN_FACTS = 100

ASK_PROMPT = """
Below are facts about {name} that were found on the internet and checked against their sources.
- "Corroborated" facts are stated on 2 or more independent websites.
- "Single source" facts are stated on only 1 website. Treat them as less certain.
- "Conflicts" are facts where sources disagree. Do not choose one value without saying so.
- "Excluded" facts are likely about a different person. Do not use them.

---
{facts_report}
---

Below are passages from the web pages that were read. They were selected because they are similar to the question. Use them for details that the facts do not have. A passage can be about a different person with the same name: use it only if it fits the facts above.

---
{passages}
---

{question}

Base your answer only on these facts and passages. Cite the source URL for each fact or passage that you use, for example "(source: https://...)". Say when a fact is single-source or in conflict.
"""


# A run with more web agents than this asks for confirmation first.
CONFIRM_AGENTS = 10

STATUS_LABELS = [
    (facts.CORROBORATED, "Corroborated (2+ websites)"),
    (facts.SINGLE_SOURCE, "Single source"),
    (facts.CONFLICT, "Conflicts"),
    (facts.EXCLUDED, "Excluded (other person)"),
]


def subject_name(name, anchor=""):
    return f"{name} ({anchor})" if anchor else name


def build_web_agent(
    name, fact_store, passage_store=None, max_iterations=web_agent.DEFAULT_MAX_ITERATIONS, verbose=False
):
    tools = [
        get_search_tool(),
        get_read_link_tool(
            name=name, example_instructions=SCRAPING_INSTRUCTIONS, fact_store=fact_store, passage_store=passage_store
        ),
    ]
    tools = [console.watch_tool(t) for t in tools]
    return web_agent.build_web_agent(tools, max_iterations=max_iterations, verbose=verbose)


def gather_facts(
    name,
    anchor="",
    topics=15,
    rounds=3,
    workers=5,
    max_iterations=web_agent.DEFAULT_MAX_ITERATIONS,
    known_facts=(),
    verbose=False,
):
    """Run the web agents. Returns (agent notes, list of Fact, list of Passage)."""
    subject = subject_name(name, anchor)
    fact_store = facts.FactStore()
    passage_store = passages.PassageStore()
    gather_prompt = GATHER_PROMPT.format(name=subject)
    known = [f"- {f.field}: {f.value}" for f in known_facts if f.field != facts.LINK_FIELD][:MAX_KNOWN_FACTS]
    if known:
        gather_prompt += KNOWN_FACTS_PROMPT.format(known="\n".join(known))
    knowlege_chunks = knowledge_agent.run_knowledge_agent(
        gather_prompt,
        build_web_agent_func=lambda: build_web_agent(subject, fact_store, passage_store, max_iterations, verbose),
        deep_dive_topics=topics,
        deep_dive_rounds=rounds,
        max_workers=workers,
        name=subject,
    )
    return "\n\n".join(knowlege_chunks), fact_store.all(), passage_store.all()


def answer(subject, report, question, n_passages=12, model=None):
    """Answer `question` from the verified facts report and the most similar page passages."""
    return answer_with_passages(subject, report, question, n_passages, model)[0]


def answer_with_passages(subject, report, question, n_passages=12, model=None):
    """Like `answer`, but also returns the passages that went into the prompt, as (score, Passage)."""
    model = model or llm.get_default_llm()
    found = []
    stored = passages.count(subject) if n_passages > 0 else 0
    if stored:
        found = passages.search(subject, question, llm.get_default_embeddings(), k=n_passages)
        ui.detail(f"Using {len(found)} of {stored} stored page passages.")
    prompt = ASK_PROMPT.format(
        name=subject, facts_report=report, passages=passages.format_passages(found), question=question
    )
    return llm.invoke_cached(prompt, model), found


# The API key that each provider needs. None: no key.
LLM_KEYS = {"openai": "OPENAI_API_KEY", "mistral": "MISTRAL_API_KEY", "glm": "MISTRAL_API_KEY"}
SEARCH_KEYS = {"serper": "SERPER_API_KEY", "keenable": "KEENABLE_API_KEY", "kagi": "KAGI_API_KEY", "duckduckgo": None}
FETCHER_KEYS = {"jina": None, "firecrawl": "FIRECRAWL_API_KEY", "scrapingbee": "SCRAPINGBEE_API_KEY"}


def _choices(names):
    return ", ".join(f"'{n}'" for n in names)


def missing_settings():
    """Problems with the environment that stop a run, as readable messages."""
    problems = []
    llm_name = llm.llm_provider()
    llm_key = LLM_KEYS.get(llm_name)
    if llm_key is None:
        problems.append(f"LLM_OSINT_LLM_PROVIDER={llm_name!r} is not known. Use {_choices(LLM_KEYS)}.")
    elif not os.environ.get(llm_key):
        problems.append(f"{llm_key} is not set. The language models need it.")
    provider = (os.environ.get("LLM_OSINT_SEARCH_PROVIDER") or "serper").lower()
    key = SEARCH_KEYS.get(provider)
    if provider not in SEARCH_KEYS:
        problems.append(f"LLM_OSINT_SEARCH_PROVIDER={provider!r} is not known. Use {_choices(SEARCH_KEYS)}.")
    elif key and not os.environ.get(key):
        problems.append(f"{key} is not set. The search provider '{provider}' needs it.")
    fetchers = link_scraping.fetchers()
    if not any(name in fetchers and (key is None or os.environ.get(key)) for name, key in FETCHER_KEYS.items()):
        needed = [key for name, key in FETCHER_KEYS.items() if name in fetchers and key]
        hint = f"Set {' or '.join(needed)}, or add" if needed else "Add"
        problems.append(f"No page fetcher can run. {hint} 'jina' to LLM_OSINT_FETCHERS.")
    return problems


def _plan_rows(args):
    agents = 1 + args.topics * args.rounds
    provider = (os.environ.get("LLM_OSINT_SEARCH_PROVIDER") or "serper").lower()
    fetchers = " → ".join(link_scraping.fetchers())
    if "jina" in link_scraping.fetchers() and not os.environ.get("JINA_API_KEY"):
        fetchers += " (Jina without key: 20 pages/min)"
    return agents, [
        ("Web agents", f"1 + {args.topics} topics × {args.rounds} rounds = {agents}"),
        ("Tool calls", f"up to {args.max_iterations} per agent, {args.workers} agents at a time"),
        ("Search", provider),
        ("Page fetch", fetchers),
    ]


def build_parser():
    parser = argparse.ArgumentParser(
        prog="llm-osint",
        description="Research a person on the web with LLM agents, verify the facts, and answer questions about them.",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog="""examples:
  llm-osint "Jane Doe" --anchor "ML engineer in Austin" --topics 3 --rounds 1
  llm-osint "Jane Doe" --ask "Create a markdown resume."
  llm-osint "Jane Doe" --refresh --yes

Research on other persons needs a legal basis. See the README.""",
    )
    parser.add_argument("name", help="name of the person")
    parser.add_argument(
        "--anchor", default="", help='known facts that identify the person, e.g. "ML engineer in Austin, TX"'
    )

    ask = parser.add_argument_group("questions")
    ask.add_argument("--ask", metavar="QUESTION", help="answer this question, then exit")
    ask.add_argument(
        "--passages",
        type=int,
        default=12,
        metavar="N",
        help="page passages per question; 0 uses only the facts (default: 12)",
    )
    ask.add_argument("--no-chat", action="store_true", help="do not ask for questions after the run")

    scope = parser.add_argument_group("search scope and cost")
    scope.add_argument("--topics", type=int, default=15, metavar="N", help="deep-dive agents per round (default: 15)")
    scope.add_argument("--rounds", type=int, default=3, metavar="N", help="deep-dive rounds (default: 3)")
    scope.add_argument(
        "--workers", type=int, default=5, metavar="N", help="agents that run at the same time (default: 5)"
    )
    scope.add_argument(
        "--max-iterations",
        type=int,
        default=web_agent.DEFAULT_MAX_ITERATIONS,
        metavar="N",
        help=f"tool calls per agent (default: {web_agent.DEFAULT_MAX_ITERATIONS})",
    )
    scope.add_argument("-y", "--yes", action="store_true", help="start large runs without confirmation")

    store = parser.add_argument_group("stored results")
    store.add_argument(
        "--max-age",
        type=float,
        default=30,
        metavar="DAYS",
        help="reuse stored facts if the last run is newer (default: 30)",
    )
    store.add_argument("--refresh", action="store_true", help="search again and add to the stored facts")
    store.add_argument("--no-cache", action="store_true", help="do not read or write the API cache")
    store.add_argument(
        "--out", default=".", metavar="DIR", help="folder for the report files (default: current folder)"
    )

    out = parser.add_argument_group("output")
    out.add_argument("-v", "--verbose", action="store_true", help="also show the full LangChain agent log")
    out.add_argument("-q", "--quiet", action="store_true", help="hide the line for each search and page")
    out.add_argument("--no-color", action="store_true", help="no colors (also: NO_COLOR=1)")
    return parser


def _print_summary(claims, files):
    by_status = {status: 0 for status, _ in STATUS_LABELS}
    for claim in claims:
        by_status[claim.status] += 1
    ui.table([(label, by_status[status]) for status, label in STATUS_LABELS])
    ui.info("")
    for label, path in files:
        ui.info(f"{label:<8} {ui.style(path, 'cyan')}")


def _chat(subject, report, n_passages, model):
    ui.step("Ask questions")
    ui.detail("Type a question and press Enter. Press Enter on an empty line to quit.")
    while True:
        try:
            question = input(ui.style("\n? ", "magenta", "bold")).strip()
        except EOFError:
            break
        if not question or question.lower() in ("q", "quit", "exit"):
            break
        ui.box("Answer", answer(subject, report, question, n_passages, model))


def run(args):
    if args.no_cache:
        cache_utils.cache_options["cache"] = False
    subject = subject_name(args.name, args.anchor)
    base_fn = re.sub(r"[^\w]", "", args.name).lower() or "subject"
    os.makedirs(args.out, exist_ok=True)
    notes_path = os.path.join(args.out, base_fn + ".txt")
    report_path = os.path.join(args.out, base_fn + ".facts.md")

    ui.reset()
    ui.title(f"llm-osint · {subject}")
    facts.remember_subject(subject, args.name, args.anchor)

    stored = facts.load_facts(subject)
    last = facts.last_run(subject)
    age_days = (time.time() - last["finished"]) / cache_utils.DAY if last else None
    if args.refresh or last is None or age_days > args.max_age:
        problems = missing_settings()
        if problems:
            for p in problems:
                ui.error(p)
            ui.error("Set the missing values and start again. See 'Install llm_osint' in the README.")
            return 2
        agents, rows = _plan_rows(args)
        ui.step("Plan")
        ui.table(rows)
        if stored:
            ui.detail(f"{len(stored)} stored facts from earlier runs go to the agents as known facts.")
        if agents > CONFIRM_AGENTS and not args.yes:
            if not console.confirm(f"Start {agents} web agents? This can cause high API fees.", default=True):
                ui.info("Stopped. Use --topics and --rounds for a smaller run.")
                return 1
        notes, new_facts, new_passages = gather_facts(
            args.name,
            anchor=args.anchor,
            topics=args.topics,
            rounds=args.rounds,
            workers=args.workers,
            max_iterations=args.max_iterations,
            known_facts=stored,
            verbose=args.verbose,
        )
        added = facts.save_run(subject, notes, new_facts)
        added_passages = passages.save_passages(subject, new_passages)
        c = ui.counts
        ui.step(f"Research done in {ui.elapsed()}")
        ui.table(
            [
                ("Searches", f"{c['searches']}" + (f" ({c['search_errors']} failed)" if c["search_errors"] else "")),
                ("Pages read", f"{c['pages']}" + (f" ({c['page_errors']} failed)" if c["page_errors"] else "")),
                ("Facts found", f"{len(new_facts)} ({added} new)"),
                ("Page passages", f"{added_passages} new"),
            ]
        )
    else:
        notes = last["notes"]
        ui.step("Stored results")
        ui.info(f"Using {len(stored)} facts from a run {age_days:.1f} days ago. Use --refresh to search again.")
    with open(notes_path, "w") as f:
        f.write(notes)

    fact_list = facts.load_facts(subject)
    ui.step(f"Verifying {len(fact_list)} facts")
    model = llm.get_default_llm()
    claims = facts.verify_facts(fact_list, subject=args.name, anchor=args.anchor, model=model)
    report = facts.format_report(claims, subject)
    with open(report_path, "w") as f:
        f.write(report)
    _print_summary(claims, [("Report", report_path), ("Notes", notes_path)])

    if args.ask:
        ui.step(args.ask)
        ui.box("Answer", answer(subject, report, args.ask, args.passages, model))
    elif not args.no_chat and sys.stdin.isatty():
        _chat(subject, report, args.passages, model)

    if args.verbose:
        ui.step("Cache use")
        ui.detail(cache_utils.format_stats())
    ui._print()
    ui.ok(f"Done in {ui.elapsed()}")
    return 0


def main(argv=None):
    args = build_parser().parse_args(argv)
    if args.no_color:
        ui.color = False
    ui.level = console.QUIET if args.quiet else console.NORMAL
    try:
        return run(args)
    except KeyboardInterrupt:
        ui._print()
        ui.warn("Stopped by Ctrl+C. This run saved no new facts.")
        return 130


if __name__ == "__main__":
    sys.exit(main())
