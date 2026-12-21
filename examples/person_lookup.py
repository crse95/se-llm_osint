"""
$ python examples\person_lookup.py "Jeff Bezos" --anchor "founder of Amazon" --ask "Summarize his career."
"""

import re
import time
from llm_osint.tools.search import get_search_tool
from llm_osint.tools.read_link import get_read_link_tool
from llm_osint import knowledge_agent, web_agent, cache_utils, facts, llm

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

{question}

Base your answer only on these facts. Cite the source URL for each fact that you use. Say when a fact is single-source or in conflict.
"""


def subject_name(name, anchor=""):
    return f"{name} ({anchor})" if anchor else name


def build_web_agent(name, fact_store, max_iterations=web_agent.DEFAULT_MAX_ITERATIONS):
    tools = [
        get_search_tool(),
        get_read_link_tool(name=name, example_instructions=SCRAPING_INSTRUCTIONS, fact_store=fact_store),
    ]
    return web_agent.build_web_agent(tools, max_iterations=max_iterations)


def gather_facts(
    name,
    anchor="",
    topics=15,
    rounds=3,
    workers=5,
    max_iterations=web_agent.DEFAULT_MAX_ITERATIONS,
    known_facts=(),
):
    """Run the web agents. Returns (agent notes, list of Fact)."""
    subject = subject_name(name, anchor)
    fact_store = facts.FactStore()
    gather_prompt = GATHER_PROMPT.format(name=subject)
    known = [f"- {f.field}: {f.value}" for f in known_facts if f.field != facts.LINK_FIELD][:MAX_KNOWN_FACTS]
    if known:
        gather_prompt += KNOWN_FACTS_PROMPT.format(known="\n".join(known))
    knowlege_chunks = knowledge_agent.run_knowledge_agent(
        gather_prompt,
        build_web_agent_func=lambda: build_web_agent(subject, fact_store, max_iterations),
        deep_dive_topics=topics,
        deep_dive_rounds=rounds,
        max_workers=workers,
        name=subject,
    )
    return "\n\n".join(knowlege_chunks), fact_store.all()


if __name__ == "__main__":
    import argparse

    parser = argparse.ArgumentParser()
    parser.add_argument("name")
    parser.add_argument("--ask")
    parser.add_argument(
        "--anchor", default="", help='known facts that identify the person, e.g. "ML engineer in Austin, TX"'
    )
    parser.add_argument("--topics", type=int, default=15, help="deep-dive agents per round")
    parser.add_argument("--rounds", type=int, default=3, help="deep-dive rounds")
    parser.add_argument("--workers", type=int, default=5, help="agents that run at the same time")
    parser.add_argument(
        "--max-iterations", type=int, default=web_agent.DEFAULT_MAX_ITERATIONS, help="tool calls per agent"
    )
    parser.add_argument(
        "--max-age", type=float, default=30, help="reuse stored facts if the last run is newer than this (days)"
    )
    parser.add_argument("--refresh", action="store_true", help="always search again and add to the stored facts")
    parser.add_argument("--no-cache", action="store_true", help="do not read or write the API cache")
    args = parser.parse_args()
    if args.no_cache:
        cache_utils.cache_options["cache"] = False

    base_fn = re.sub(r"[^\w]", "", args.name).lower()
    subject = subject_name(args.name, args.anchor)

    stored = facts.load_facts(subject)
    last = facts.last_run(subject)
    age_days = (time.time() - last["finished"]) / cache_utils.DAY if last else None
    if args.refresh or last is None or age_days > args.max_age:
        notes, new_facts = gather_facts(
            args.name,
            anchor=args.anchor,
            topics=args.topics,
            rounds=args.rounds,
            workers=args.workers,
            max_iterations=args.max_iterations,
            known_facts=stored,
        )
        added = facts.save_run(subject, notes, new_facts)
        print(f"Run found {len(new_facts)} facts, {added} of them new.")
    else:
        notes = last["notes"]
        print(f"Reusing {len(stored)} stored facts from a run {age_days:.1f} days ago. Use --refresh to search again.")
    with open(base_fn + ".txt", "w") as f:
        f.write(notes)

    fact_list = facts.load_facts(subject)
    model = llm.get_default_llm()
    claims = facts.verify_facts(fact_list, subject=args.name, anchor=args.anchor, model=model)
    report = facts.format_report(claims, subject)
    with open(base_fn + ".facts.md", "w") as f:
        f.write(report)
    print(f"{len(fact_list)} facts, {len(claims)} claims. Report: {base_fn}.facts.md")

    if args.ask:
        print(llm.invoke_cached(ASK_PROMPT.format(name=subject, facts_report=report, question=args.ask), model))

    print("Cache use this run:\n" + cache_utils.format_stats())
