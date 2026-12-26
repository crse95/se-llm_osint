from concurrent.futures import ThreadPoolExecutor
from typing import List, Callable, Optional
import re

from langchain.agents.agent import AgentExecutor
from llm_osint import knowledge_agent_constants, llm
from llm_osint.console import RunStopped, agent_label, short, ui

# A list item: "1. x", "1) x", "- x", "* x" or "• x".
_TOPIC_LINE = re.compile(r"^\s*(?:\d+[.)]|[-*•])\s+(\S.*?)\s*$")


def run_chain_with_retries(agent_chain: AgentExecutor, retries: int, **agent_run_kwargs) -> str:
    exception = None
    for _ in range(max(retries, 1)):
        try:
            result = agent_chain.invoke(agent_run_kwargs)
            output = result["output"] if isinstance(result, dict) else result
            if isinstance(result, dict):
                steps = result.get("intermediate_steps") or []
                # Tool-happy models (e.g. Mistral) can hit max_iterations without
                # writing a final summary. The tool observations are already
                # digested extractions, so salvage them as the knowledge chunk
                # instead of the useless "Agent stopped due to max iterations.".
                if "max iterations" in str(output).lower() and steps:
                    output = "\n\n".join(str(obs) for _, obs in steps)
            return llm.content_to_text(output)
        except RunStopped:
            raise
        except Exception as e:
            exception = e
    raise exception


def parse_topics(text: str) -> List[str]:
    """Get the items of a numbered or bulleted list. Skips other lines and duplicates."""
    topics = []
    seen = set()
    for line in text.splitlines():
        match = _TOPIC_LINE.match(line)
        if not match:
            continue
        topic = match.group(1)
        if topic.lower() not in seen:
            seen.add(topic.lower())
            topics.append(topic)
    return topics


def run_knowledge_agent(
    gather_prompt: str,
    build_web_agent_func: Callable[[], AgentExecutor],
    deep_dive_topics: int,
    deep_dive_rounds: int,
    retries: Optional[int] = 3,
    model: Optional[llm.LLMModel] = None,
    max_workers: int = 1,
    **prompt_args,
) -> List[str]:
    """Gather knowledge with one initial web agent, then `deep_dive_topics` web agents
    per round for `deep_dive_rounds` rounds. Up to `max_workers` agents of a round run
    at the same time."""
    if model is None:
        model = llm.get_default_llm()
    ui.step("First sweep (1 web agent)")
    agent_label.set("sweep")
    initial_agent_chain = build_web_agent_func()
    initial_info_chunk = run_chain_with_retries(
        initial_agent_chain,
        retries,
        input=knowledge_agent_constants.INITIAL_WEB_AGENT_PROMPT.format(gather_prompt=gather_prompt),
    )
    agent_label.set("")
    ui.ok("First sweep done")
    knowledge_chunks = [initial_info_chunk]
    for round_no in range(1, deep_dive_rounds + 1):
        ui.check_cancelled()
        round_knowlege = "\n\n".join(knowledge_chunks)
        deep_dive_area_prompt = knowledge_agent_constants.DEEP_DIVE_LIST_PROMPT.format(
            num_topics=deep_dive_topics, gather_prompt=gather_prompt, current_knowlege=round_knowlege, **prompt_args
        )
        deep_dive_list = llm.content_to_text(model.invoke(deep_dive_area_prompt).content)
        deep_dive_areas = parse_topics(deep_dive_list)[:deep_dive_topics]
        if not deep_dive_areas:
            ui.warn("The model returned no topic list. Deep-dive rounds stop here.")
            ui.detail(deep_dive_list[:500])
            break
        ui.step(f"Deep-dive round {round_no}/{deep_dive_rounds}: {len(deep_dive_areas)} topics")
        ui.bullet_list(deep_dive_areas)
        labels = {topic: f"{round_no}.{i}" for i, topic in enumerate(deep_dive_areas, 1)}

        def run_topic(deep_dive_topic: str) -> str:
            ui.check_cancelled()
            agent_label.set(labels[deep_dive_topic])
            deep_dive_web_agent_prompt = knowledge_agent_constants.DEEP_DIVE_WEB_AGENT_PROMPT.format(
                gather_prompt=gather_prompt,
                current_knowlege=round_knowlege,
                deep_dive_topic=deep_dive_topic,
            )
            result = run_chain_with_retries(build_web_agent_func(), retries, input=deep_dive_web_agent_prompt)
            ui.ok(short(deep_dive_topic, 90), label=labels[deep_dive_topic])
            return result

        with ThreadPoolExecutor(max_workers=max(max_workers, 1)) as pool:
            knowledge_chunks.extend(pool.map(run_topic, deep_dive_areas))
    return knowledge_chunks
