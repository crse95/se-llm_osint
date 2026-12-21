"""
$ python examples\person_lookup.py "Jeff Bezos"
"""
import re
from llm_osint.tools.search import get_search_tool
from llm_osint.tools.read_link import get_read_link_tool
from llm_osint import knowledge_agent, web_agent, cache_utils, llm

SCRAPING_INSTRUCTIONS = """
For example
- name:
- location:
- age:
- job title:
- projects:
- hobbies:
- people they know:
- common activities:
- interesting personal links:
- key dates:
- coworkers:
- friends:
"""

GATHER_PROMPT = """
Learn as much as possible about {name} like their job, hobbies, common daily activites, friends, social media, interests, personality traits, preferences, and aspirations.
"""

ASK_PROMPT = """
Given these details about {name}.

---
{internet_content}
---

{question}
"""


def build_web_agent(name, max_iterations=web_agent.DEFAULT_MAX_ITERATIONS):
    tools = [get_search_tool(), get_read_link_tool(name=name, example_instructions=SCRAPING_INSTRUCTIONS)]
    return web_agent.build_web_agent(tools, max_iterations=max_iterations)


@cache_utils.cache_func
def fetch_internet_content(
    name, topics=15, rounds=3, workers=5, max_iterations=web_agent.DEFAULT_MAX_ITERATIONS
) -> str:
    knowlege_chunks = knowledge_agent.run_knowledge_agent(
        GATHER_PROMPT.format(name=name),
        build_web_agent_func=lambda: build_web_agent(name, max_iterations),
        deep_dive_topics=topics,
        deep_dive_rounds=rounds,
        max_workers=workers,
        name=name,
    )
    return "\n\n".join(knowlege_chunks)


if __name__ == "__main__":
    import argparse

    parser = argparse.ArgumentParser()
    parser.add_argument("name")
    parser.add_argument("--ask")
    parser.add_argument("--topics", type=int, default=15, help="deep-dive agents per round")
    parser.add_argument("--rounds", type=int, default=3, help="deep-dive rounds")
    parser.add_argument("--workers", type=int, default=5, help="agents that run at the same time")
    parser.add_argument(
        "--max-iterations", type=int, default=web_agent.DEFAULT_MAX_ITERATIONS, help="tool calls per agent"
    )
    args = parser.parse_args()

    fn = re.sub(r"[^\w]", "", args.name).lower() + ".txt"

    content = fetch_internet_content(
        args.name, topics=args.topics, rounds=args.rounds, workers=args.workers, max_iterations=args.max_iterations
    )
    with open(fn, "w") as f:
        f.write(content)

    if args.ask:
        model = llm.get_default_llm()
        print(model.invoke(ASK_PROMPT.format(name=args.name, internet_content=content, question=args.ask)).content)
