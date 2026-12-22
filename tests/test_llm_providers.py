import pytest

from langchain_mistralai import ChatMistralAI
from langchain_openai import ChatOpenAI

from llm_osint import cache_utils, llm

# ChatMistralAI warns when non-default kwargs (parallel_tool_calls) are
# transferred into model_kwargs; that transfer is intended here.
pytestmark = pytest.mark.filterwarnings("ignore:WARNING! parallel_tool_calls is not default parameter")


@pytest.fixture(autouse=True)
def env(monkeypatch):
    monkeypatch.delenv("LLM_OSINT_LLM_PROVIDER", raising=False)
    monkeypatch.delenv("LLM_OSINT_LLM_MODEL", raising=False)
    monkeypatch.delenv("LLM_OSINT_LLM_FAST_MODEL", raising=False)
    monkeypatch.delenv("LLM_OSINT_REASONING_EFFORT", raising=False)
    monkeypatch.setenv("MISTRAL_API_KEY", "mistral-test-key")
    monkeypatch.setenv("OPENAI_API_KEY", "openai-test-key")


def test_unset_provider_builds_chatopenai():
    main = llm.get_default_llm()
    fast = llm.get_default_fast_llm()
    assert isinstance(main, ChatOpenAI)
    assert isinstance(fast, ChatOpenAI)
    assert main.model_name == "gpt-5.5"
    assert fast.model_name == "gpt-5.4-mini"


def test_mistral_provider_builds_chatmistralai(monkeypatch):
    monkeypatch.setenv("LLM_OSINT_LLM_PROVIDER", "mistral")
    main = llm.get_default_llm()
    fast = llm.get_default_fast_llm()
    assert isinstance(main, ChatMistralAI)
    assert main.model == "mistral-large-latest"
    assert main.mistral_api_key.get_secret_value() == "mistral-test-key"
    assert isinstance(fast, ChatMistralAI)
    assert fast.model == "mistral-small-latest"


def test_glm_provider_builds_chatmistralai(monkeypatch):
    monkeypatch.setenv("LLM_OSINT_LLM_PROVIDER", "glm")
    main = llm.get_default_llm()
    fast = llm.get_default_fast_llm()
    assert isinstance(main, ChatMistralAI)
    assert main.model == "zai-glm-5-3"
    assert main.mistral_api_key.get_secret_value() == "mistral-test-key"
    assert isinstance(fast, ChatMistralAI)
    assert fast.model == "zai-glm-5-3-flash"


def test_mistral_client_models_can_be_overridden(monkeypatch):
    monkeypatch.setenv("LLM_OSINT_LLM_PROVIDER", "glm")
    monkeypatch.setenv("LLM_OSINT_LLM_MODEL", "custom-model")
    monkeypatch.setenv("LLM_OSINT_LLM_FAST_MODEL", "custom-fast-model")
    assert llm.get_default_llm().model == "custom-model"
    assert llm.get_default_fast_llm().model == "custom-fast-model"


def test_reasoning_effort_reaches_mistral_model_kwargs(monkeypatch):
    monkeypatch.setenv("LLM_OSINT_LLM_PROVIDER", "mistral")
    monkeypatch.setenv("LLM_OSINT_REASONING_EFFORT", "high")
    assert llm.get_default_llm().model_kwargs["reasoning_effort"] == "high"


def test_reasoning_effort_absent_when_unset_mistral(monkeypatch):
    monkeypatch.setenv("LLM_OSINT_LLM_PROVIDER", "mistral")
    assert "reasoning_effort" not in llm.get_default_llm().model_kwargs


@pytest.mark.parametrize("effort", ["low", "high", "max"])
def test_reasoning_effort_valid_values_reach_openai(monkeypatch, effort):
    monkeypatch.setenv("LLM_OSINT_REASONING_EFFORT", effort)
    assert llm.get_default_llm().reasoning_effort == effort


def test_openai_reasoning_effort_defaults_to_high():
    assert llm.get_default_llm().reasoning_effort == "high"
    assert llm.get_default_fast_llm().reasoning_effort is None


def test_openai_embeddings_are_the_default():
    assert llm.get_default_embeddings().model == "text-embedding-3-small"


@pytest.mark.parametrize("provider", ["mistral", "glm"])
def test_mistral_platform_providers_embed_without_openai(monkeypatch, provider):
    from langchain_mistralai import embeddings

    monkeypatch.setattr(embeddings.Tokenizer, "from_pretrained", lambda *a, **k: embeddings.DummyTokenizer())
    monkeypatch.delenv("OPENAI_API_KEY")
    monkeypatch.setenv("LLM_OSINT_LLM_PROVIDER", provider)
    embedder = llm.get_default_embeddings()
    assert type(embedder).__name__ == "MistralAIEmbeddings"
    assert embedder.model == "mistral-embed"


def test_cache_key_depends_on_mistral_reasoning_effort(monkeypatch):
    monkeypatch.setenv("LLM_OSINT_LLM_PROVIDER", "mistral")

    def key():
        return cache_utils._cache_key(llm.invoke_cached, ("q", llm.get_default_llm()), {})

    unset = key()
    monkeypatch.setenv("LLM_OSINT_REASONING_EFFORT", "high")
    assert key() != unset


def test_reasoning_effort_never_set_on_fast_model(monkeypatch):
    monkeypatch.setenv("LLM_OSINT_REASONING_EFFORT", "high")
    monkeypatch.setenv("LLM_OSINT_LLM_PROVIDER", "mistral")
    assert "reasoning_effort" not in llm.get_default_fast_llm().model_kwargs
    monkeypatch.setenv("LLM_OSINT_LLM_PROVIDER", "openai")
    assert llm.get_default_fast_llm().reasoning_effort is None


def test_invalid_reasoning_effort_is_ignored_with_warning(monkeypatch, capsys):
    monkeypatch.setenv("LLM_OSINT_LLM_PROVIDER", "mistral")
    monkeypatch.setenv("LLM_OSINT_REASONING_EFFORT", "medium")
    model = llm.get_default_llm()
    assert "reasoning_effort" not in model.model_kwargs
    assert "LLM_OSINT_REASONING_EFFORT" in capsys.readouterr().err
