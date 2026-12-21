from langchain_openai import ChatOpenAI
from langchain_core.language_models.chat_models import BaseChatModel

from llm_osint import cache_utils

LLMModel = BaseChatModel

# GPT-5-era models run on the Responses API and reject a custom `temperature`
# and `stop` sequences, so neither is set here (the tool-calling agent in
# web_agent.py drives the model with native function calling, not stop tokens).
default_fast_llm_options = dict(model="gpt-5.4-mini", request_timeout=120, max_retries=10)
# High reasoning effort: more reasoning tokens per agent step, for better search plans and synthesis.
default_llm_options = dict(model="gpt-5.5", reasoning_effort="high", request_timeout=300, max_retries=10)


def get_default_fast_llm() -> LLMModel:
    return ChatOpenAI(**default_fast_llm_options)


def get_default_llm() -> LLMModel:
    return ChatOpenAI(**default_llm_options)


@cache_utils.cache_func
def invoke_cached(prompt: str, model: LLMModel) -> str:
    """One LLM call, cached by prompt and model settings with no expiry."""
    return model.invoke(prompt).content


# Embeddings for the passage store (retrieval for --ask).
default_embedding_options = dict(model="text-embedding-3-small", chunk_size=256, max_retries=10)


def get_default_embeddings():
    from langchain_openai import OpenAIEmbeddings

    return OpenAIEmbeddings(**default_embedding_options)
