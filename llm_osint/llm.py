import os
import sys

from langchain_openai import ChatOpenAI
from langchain_core.language_models.chat_models import BaseChatModel

from llm_osint import cache_utils

LLMModel = BaseChatModel

# GPT-5-era models run on the Responses API and reject a custom `temperature`
# and `stop` sequences, so neither is set here (the tool-calling agent in
# web_agent.py drives the model with native function calling, not stop tokens).
# Reasoning effort applies to the main model only. LLM_OSINT_REASONING_EFFORT
# (low/high/max) sets it. Unset means "high" for OpenAI (more reasoning tokens
# per agent step) and no parameter for the Mistral platform.
default_fast_llm_options = dict(model="gpt-5.4-mini", request_timeout=120, max_retries=10)
default_llm_options = dict(model="gpt-5.5", request_timeout=300, max_retries=10)

# Providers served by the Mistral platform ("mistral", "glm") need the native
# ChatMistralAI client: langchain-openai serializes assistant tool-call
# messages with a list content body that the API rejects with a 422. Models
# default per provider and can be overridden with LLM_OSINT_LLM_MODEL /
# LLM_OSINT_LLM_FAST_MODEL. ChatMistralAI must not be given request_timeout:
# the client leaks it into the request body, which the API rejects with a 422.
MISTRAL_CLIENT_PROVIDERS = {
    "mistral": ("mistral-large-latest", "mistral-small-latest"),
    "glm": ("zai-glm-5-3", "zai-glm-5-3-flash"),
}

VALID_REASONING_EFFORTS = ("low", "high", "max")
DEFAULT_OPENAI_REASONING_EFFORT = "high"


def llm_provider() -> str:
    return (os.environ.get("LLM_OSINT_LLM_PROVIDER") or "openai").lower()


def _llm_options(fast: bool) -> dict:
    provider = llm_provider()
    if provider in MISTRAL_CLIENT_PROVIDERS:
        default_model, default_fast_model = MISTRAL_CLIENT_PROVIDERS[provider]
        model = os.environ.get("LLM_OSINT_LLM_FAST_MODEL" if fast else "LLM_OSINT_LLM_MODEL")
        if model is None:
            model = default_fast_model if fast else default_model
        return dict(model=model, max_retries=10)
    return default_fast_llm_options if fast else default_llm_options


def _reasoning_effort() -> str | None:
    """LLM_OSINT_REASONING_EFFORT for the main model: low, high or max.

    Unset (or empty) means the parameter is omitted entirely. An invalid value
    is ignored with a warning so a bad env var never crashes a run.
    """
    value = os.environ.get("LLM_OSINT_REASONING_EFFORT")
    if not value:
        return None
    value = value.strip().lower()
    if value not in VALID_REASONING_EFFORTS:
        print(
            f"Ignoring invalid LLM_OSINT_REASONING_EFFORT={value!r}; use low, high or max.",
            file=sys.stderr,
        )
        return None
    return value


def content_to_text(content) -> str:
    """Flatten model content into plain text.

    Models on the Mistral platform (e.g. GLM) can return `content` as a list
    of chunks (thinking + text blocks) instead of a plain string.
    """
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        parts = [part.get("text", "") for part in content if isinstance(part, dict) and part.get("type") == "text"]
        if parts:
            return "\n".join(p for p in parts if p)
    return str(content)


def _build_llm(options: dict, fast: bool = False) -> LLMModel:
    # The fast model never gets a reasoning effort: it runs the cheap
    # map/reduce steps where extra reasoning tokens are not worth the cost.
    effort = None if fast else _reasoning_effort()
    if llm_provider() in MISTRAL_CLIENT_PROVIDERS:
        from langchain_mistralai import ChatMistralAI

        # parallel_tool_calls=False (passed through to the request body via
        # model_kwargs): models on the Mistral platform sometimes emit
        # duplicate tool call ids when making parallel calls, which the API
        # then rejects with a 400 on the next turn when the message is
        # echoed back. ChatMistralAI has no native reasoning_effort field,
        # so it travels through model_kwargs to reach the request body.
        mistral_options = dict(options)
        if effort:
            mistral_options["model_kwargs"] = {"reasoning_effort": effort}
        return ChatMistralAI(
            api_key=os.environ["MISTRAL_API_KEY"],
            parallel_tool_calls=False,
            **mistral_options,
        )
    openai_options = dict(options)
    if not fast:
        effort = effort or DEFAULT_OPENAI_REASONING_EFFORT
    if effort:
        openai_options["reasoning_effort"] = effort
    return ChatOpenAI(**openai_options)


def get_default_fast_llm() -> LLMModel:
    return _build_llm(_llm_options(fast=True), fast=True)


def get_default_llm() -> LLMModel:
    return _build_llm(_llm_options(fast=False))


@cache_utils.cache_func
def invoke_cached(prompt: str, model: LLMModel) -> str:
    """One LLM call, cached by prompt and model settings with no expiry."""
    return content_to_text(model.invoke(prompt).content)


# Embeddings for the passage store (retrieval for --ask).
default_embedding_options = dict(model="text-embedding-3-small", chunk_size=256, max_retries=10)
# The "mistral" and "glm" providers run without an OpenAI key.
mistral_embedding_options = dict(model="mistral-embed", max_retries=10)


def get_default_embeddings():
    if llm_provider() in MISTRAL_CLIENT_PROVIDERS:
        from langchain_mistralai import MistralAIEmbeddings

        return MistralAIEmbeddings(api_key=os.environ["MISTRAL_API_KEY"], **mistral_embedding_options)
    from langchain_openai import OpenAIEmbeddings

    return OpenAIEmbeddings(**default_embedding_options)
