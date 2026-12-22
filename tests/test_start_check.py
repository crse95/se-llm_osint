import pytest

from llm_osint import cli, web_agent

ENV = [
    "OPENAI_API_KEY", "MISTRAL_API_KEY", "SERPER_API_KEY", "KEENABLE_API_KEY", "KAGI_API_KEY",
    "SCRAPINGBEE_API_KEY", "FIRECRAWL_API_KEY", "LLM_OSINT_LLM_PROVIDER", "LLM_OSINT_SEARCH_PROVIDER",
    "LLM_OSINT_FETCHERS",
]  # fmt: skip


@pytest.fixture(autouse=True)
def clean_env(monkeypatch):
    for name in ENV:
        monkeypatch.delenv(name, raising=False)


@pytest.mark.parametrize("provider", ["mistral", "glm"])
def test_mistral_run_with_duckduckgo_needs_no_openai_key(monkeypatch, provider):
    monkeypatch.setenv("LLM_OSINT_LLM_PROVIDER", provider)
    monkeypatch.setenv("LLM_OSINT_SEARCH_PROVIDER", "duckduckgo")
    monkeypatch.setenv("MISTRAL_API_KEY", "m")
    assert cli.missing_settings() == []


def test_reports_the_key_of_each_provider(monkeypatch):
    monkeypatch.setenv("LLM_OSINT_LLM_PROVIDER", "mistral")
    monkeypatch.setenv("LLM_OSINT_SEARCH_PROVIDER", "kagi")
    monkeypatch.setenv("LLM_OSINT_FETCHERS", "firecrawl")
    text = " ".join(cli.missing_settings())
    assert "MISTRAL_API_KEY" in text and "KAGI_API_KEY" in text and "FIRECRAWL_API_KEY" in text
    assert "OPENAI_API_KEY" not in text


def test_unknown_llm_provider_is_reported(monkeypatch):
    monkeypatch.setenv("LLM_OSINT_LLM_PROVIDER", "mistrall")
    assert "LLM_OSINT_LLM_PROVIDER" in " ".join(cli.missing_settings())


def test_web_agent_keeps_tool_results_for_the_step_limit(monkeypatch):
    monkeypatch.setenv("OPENAI_API_KEY", "k")
    assert web_agent.build_web_agent([]).return_intermediate_steps
