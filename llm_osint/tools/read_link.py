from concurrent.futures import ThreadPoolExecutor
from typing import List, Optional

from langchain.agents import Tool

from llm_osint import facts, link_scraping, llm, llm_map_reduce, passages

CHUNK_SIZE = 4000
MAX_LINKS = 20
MAP_WORKERS = 8

# This template is formatted twice: first with the link, name and example
# instructions, then with the chunk text. So literal JSON braces are written {{{{ }}}}.
PARSE_MAP_PROMPT = """
Given this text from {link}, extract facts about {name}.

Only include facts that the text states and that are about {name}. If the text is about a different person or thing with the same name, return [].

Use the field names from this list when they fit, else a short lowercase field name:
{example_instructions}

For links that are about {name} or could give more information about {name}, use the field "link" and the URL as the value. Do not include links to generic website pages like login, privacy, or legal.

Return only a JSON array. Each item has this form:
{{{{"field": "job title", "value": "Machine Learning Engineer", "quote": "<exact words from the text that state the fact>"}}}}

The quote must be copied exactly from the text. For links, the quote can be empty.

---
{{text}}
"""

PARSE_EXAMPLE_EXTRACTION = """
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
- coworkers:
"""


class ReadLinkWrapper:
    def __init__(
        self,
        map_prompt: Optional[str] = PARSE_MAP_PROMPT,
        example_instructions: Optional[str] = PARSE_EXAMPLE_EXTRACTION,
        model: Optional[llm.LLMModel] = None,
        fact_store: Optional[facts.FactStore] = None,
        passage_store: Optional[passages.PassageStore] = None,
        **format_kwargs,
    ):
        self.model = model
        self.map_prompt = map_prompt
        self.example_instructions = example_instructions
        self.fact_store = fact_store
        self.passage_store = passage_store
        self.format_kwargs = format_kwargs

    def _extract(self, prompt: str, url: str, chunks: List[str]) -> List[facts.Fact]:
        model = self.model or llm.get_default_fast_llm()

        def extract_chunk(chunk: str) -> List[facts.Fact]:
            reply = llm_map_reduce.map(prompt, chunk, model)
            return facts.parse_facts(reply, source_url=url, source_text=chunk)

        with ThreadPoolExecutor(max_workers=MAP_WORKERS) as pool:
            results = pool.map(extract_chunk, chunks)
        return facts.dedupe(fact for chunk_facts in results for fact in chunk_facts)

    def run(self, query: str) -> str:
        query = query.strip()
        if query.lower().endswith(".pdf") and not {"jina", "firecrawl"} & set(link_scraping.fetchers()):
            # Only Jina Reader and Firecrawl convert PDFs to text.
            return "Cannot read links that end in pdf"
        try:
            _, chunks = link_scraping.fetch_page_chunks(query, CHUNK_SIZE)
            if self.passage_store is not None:
                self.passage_store.add_page(query, chunks)
            format_args = {**self.format_kwargs, "link": query, "example_instructions": self.example_instructions}
            page_facts = self._extract(self.map_prompt.format(**format_args), query, chunks)
        except Exception as e:
            # A blocked/unreachable page must not crash the run; let the agent move on.
            return f"Could not read {query!r}: {e}. Try a different link."
        if self.fact_store is not None:
            self.fact_store.add(page_facts)
        return facts.format_for_agent(page_facts, query, max_links=MAX_LINKS)


def get_read_link_tool(**kwargs) -> Tool:
    read_link = ReadLinkWrapper(**kwargs)
    return Tool(
        name="read_link",
        func=read_link.run,
        description="useful to read and extract the contents of any link. the input should be a valid url starting with http or https",
    )
