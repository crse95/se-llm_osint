import threading

from llm_osint import knowledge_agent


class _Msg:
    def __init__(self, content):
        self.content = content


class _Model:
    def __init__(self, reply):
        self.reply = reply
        self.prompts = []

    def invoke(self, prompt):
        self.prompts.append(prompt)
        return _Msg(self.reply)


class _Agent:
    def __init__(self, log, lock):
        self.log = log
        self.lock = lock

    def invoke(self, kwargs):
        with self.lock:
            self.log.append(kwargs["input"])
        return {"output": "chunk:" + kwargs["input"].strip().splitlines()[-1]}


def test_parse_topics_tolerates_formats():
    text = "Here you go:\n\n1. Jobs\n2) Hobbies\n- Friends\n* Social media\n\n3.  \n10. Education"
    assert knowledge_agent.parse_topics(text) == ["Jobs", "Hobbies", "Friends", "Social media", "Education"]


def test_parse_topics_dedupes():
    assert knowledge_agent.parse_topics("1. Jobs\n2. jobs\n3. Hobbies") == ["Jobs", "Hobbies"]


def test_runs_one_agent_per_topic_per_round_in_order():
    log, lock = [], threading.Lock()
    model = _Model("1. A\n2. B\n3. C")
    chunks = knowledge_agent.run_knowledge_agent(
        "find x",
        build_web_agent_func=lambda: _Agent(log, lock),
        deep_dive_topics=3,
        deep_dive_rounds=2,
        max_workers=3,
        model=model,
        name="x",
    )
    # 1 initial agent + 3 topics x 2 rounds
    assert len(log) == 7
    assert len(model.prompts) == 2
    assert [c.split(":", 1)[1] for c in chunks[1:]] == ["For now, specifically ONLY look into: " + t for t in "ABCABC"]


def test_topic_list_is_capped():
    log, lock = [], threading.Lock()
    model = _Model("\n".join(f"{i}. T{i}" for i in range(1, 9)))
    knowledge_agent.run_knowledge_agent(
        "find x",
        build_web_agent_func=lambda: _Agent(log, lock),
        deep_dive_topics=4,
        deep_dive_rounds=1,
        model=model,
        name="x",
    )
    assert len(log) == 1 + 4


def test_run_chain_salvages_observations_on_max_iterations():
    class _MaxIterAgent:
        def invoke(self, kwargs):
            return {
                "output": "Agent stopped due to max iterations.",
                "intermediate_steps": [("search", "obs one"), ("search", "obs two")],
            }

    out = knowledge_agent.run_chain_with_retries(_MaxIterAgent(), retries=2, input="x")
    assert out == "obs one\n\nobs two"


def test_run_chain_keeps_output_when_not_max_iterations():
    class _Agent:
        def invoke(self, kwargs):
            return {"output": "final summary", "intermediate_steps": [("search", "obs")]}

    assert knowledge_agent.run_chain_with_retries(_Agent(), retries=2, input="x") == "final summary"


def test_deep_dive_list_content_is_flattened():
    log, lock = [], threading.Lock()
    model = _Model([{"type": "thinking", "thinking": "hmm"}, {"type": "text", "text": "1. A\n2. B"}])
    chunks = knowledge_agent.run_knowledge_agent(
        "find x",
        build_web_agent_func=lambda: _Agent(log, lock),
        deep_dive_topics=2,
        deep_dive_rounds=1,
        model=model,
        name="x",
    )
    # 1 initial agent + 2 deep dive agents: the chunked content was parsed.
    assert len(log) == 3
    assert [c.split(":", 1)[1] for c in chunks[1:]] == ["For now, specifically ONLY look into: " + t for t in "AB"]


def test_chunked_agent_output_is_flattened():
    class _Chunked:
        def invoke(self, kwargs):
            return {"output": [{"type": "thinking"}, {"type": "text", "text": "done"}]}

    assert knowledge_agent.run_chain_with_retries(_Chunked(), 1, input="x") == "done"
