from typing import List, Tuple
import os
import re

import requests
from bs4 import BeautifulSoup, NavigableString
from bs4.element import PreformattedString

from llm_osint import cache_utils

MAX_LINK_LEN = 120
SCRAPE_TIMEOUT = 150
CHUNK_SEPARATOR = "\n\n"

JINA_READER_URL = "https://r.jina.ai/"
# Jina Reader waits this long (seconds) for the page to load.
JINA_PAGE_TIMEOUT = 30
# Markdown shorter than this is likely a block page or an empty JS shell.
MIN_MARKDOWN_CHARS = 200
FIRECRAWL_SCRAPE_URL = "https://api.firecrawl.dev/v2/scrape"
# Order in which read_link tries the fetchers. Set LLM_OSINT_FETCHERS to change it.
DEFAULT_FETCHERS = "jina,scrapingbee"

_JINA_HEADER = re.compile(r"^(Title|URL Source|Published Time|Warning|Markdown Content):.*$", re.MULTILINE)
_MD_HEADING = re.compile(r"^#{1,6}\s")


def _request_with_retries(retries: int, send, **request_kwargs) -> requests.Response:
    """Call `send` (requests.get or requests.post) with retries. Raises on network errors and HTTP error codes, so an error
    page is never parsed as content or cached. Client errors (4xx, except 429) are
    not retried."""
    for attempt in range(retries + 1):
        try:
            resp = send(**request_kwargs)
            resp.raise_for_status()
            return resp
        except requests.RequestException as e:
            status = getattr(getattr(e, "response", None), "status_code", None)
            if attempt == retries or (status is not None and 400 <= status < 500 and status != 429):
                raise


# Pages change slowly; re-fetch after 30 days.
@cache_utils.cache_func(ttl=30 * cache_utils.DAY)
def scrape_text(url: str, retries: int = 2) -> str:
    """Fetch the raw HTML of `url` through ScrapingBee."""
    return _request_with_retries(
        retries,
        requests.get,
        url="https://app.scrapingbee.com/api/v1/",
        params={
            "api_key": os.environ["SCRAPINGBEE_API_KEY"],
            "url": url,
            "premium_proxy": "true",
            "country_code": "us",
        },
        timeout=SCRAPE_TIMEOUT,
    ).text


@cache_utils.cache_func(ttl=30 * cache_utils.DAY)
def fetch_markdown(url: str, retries: int = 1) -> str:
    """Fetch `url` as Markdown through Jina Reader. Works without a key at a low
    rate limit; set JINA_API_KEY for a higher one."""
    headers = {
        "X-Return-Format": "markdown",
        "X-Retain-Images": "none",
        "X-Timeout": str(JINA_PAGE_TIMEOUT),
    }
    if os.environ.get("JINA_API_KEY"):
        headers["Authorization"] = f"Bearer {os.environ['JINA_API_KEY']}"
    text = _request_with_retries(
        retries, requests.get, url=JINA_READER_URL + url, headers=headers, timeout=SCRAPE_TIMEOUT
    ).text
    return _JINA_HEADER.sub("", text).strip()


@cache_utils.cache_func(ttl=30 * cache_utils.DAY)
def fetch_firecrawl(url: str, retries: int = 1) -> str:
    """Fetch `url` as Markdown through Firecrawl. Needs FIRECRAWL_API_KEY."""
    data = _request_with_retries(
        retries,
        requests.post,
        url=FIRECRAWL_SCRAPE_URL,
        headers={"Authorization": f"Bearer {os.environ['FIRECRAWL_API_KEY']}"},
        json={"url": url, "formats": ["markdown"]},
        timeout=SCRAPE_TIMEOUT,
    ).json()
    if not data.get("success"):
        raise RuntimeError(data.get("error") or f"Firecrawl scrape failed for {url}")
    return data["data"]["markdown"].strip()


def fetchers() -> List[str]:
    names = os.environ.get("LLM_OSINT_FETCHERS", DEFAULT_FETCHERS)
    return [n.strip().lower() for n in names.split(",") if n.strip()]


def fetch_page_chunks(url: str, max_size: int) -> Tuple[str, List[str]]:
    """Fetch `url` and split its text into chunks of at most `max_size` chars.

    Tries the fetchers in LLM_OSINT_FETCHERS order (default: Jina Reader Markdown,
    then ScrapingBee HTML). Returns (fetcher name, chunks). Raises the last error
    if all fetchers fail.
    """
    errors = []
    for name in fetchers():
        try:
            if name in ("jina", "firecrawl"):
                if name == "firecrawl" and not os.environ.get("FIRECRAWL_API_KEY"):
                    raise ValueError("FIRECRAWL_API_KEY is not set")
                markdown = fetch_markdown(url) if name == "jina" else fetch_firecrawl(url)
                if len(markdown) < MIN_MARKDOWN_CHARS:
                    raise ValueError(f"only {len(markdown)} chars of Markdown")
                return name, chunk_markdown(markdown, max_size)
            if name == "scrapingbee":
                if not os.environ.get("SCRAPINGBEE_API_KEY"):
                    raise ValueError("SCRAPINGBEE_API_KEY is not set")
                return name, chunk_and_strip_html(scrape_text(url), max_size)
            raise ValueError(f"unknown fetcher {name!r}")
        except Exception as e:
            errors.append(f"{name}: {e}")
    raise RuntimeError("; ".join(errors) or "no fetchers configured")


def _element_to_text(element) -> str:
    elem_text = element.get_text(" ")
    lines = (line.strip() for line in elem_text.splitlines())
    parts = (phrase.strip() for line in lines for phrase in line.split("  "))
    text = "\n".join(c for c in parts if c)

    links = []
    for link in element.find_all("a", href=True):
        if len(link["href"]) <= MAX_LINK_LEN:
            links.append(link["href"])
    if not links:
        return text
    return text + "\n\nLinks: " + " ".join(sorted(set(links)))


def _split_text(text: str, max_size: int) -> List[str]:
    """Split plain text at whitespace into pieces of at most `max_size` chars."""
    pieces = []
    current = ""
    for word in text.split():
        while len(word) > max_size:
            if current:
                pieces.append(current)
                current = ""
            pieces.append(word[:max_size])
            word = word[max_size:]
        if current and len(current) + 1 + len(word) > max_size:
            pieces.append(current)
            current = word
        elif word:
            current = f"{current} {word}" if current else word
    if current:
        pieces.append(current)
    return pieces


def _chunk_element(element, max_size: int) -> List[str]:
    if isinstance(element, NavigableString):
        # Comments, doctypes, CDATA etc. are not page text.
        if isinstance(element, PreformattedString):
            return []
        return _split_text(str(element), max_size)
    text = _element_to_text(element)
    if not text.strip():
        return []
    if len(text) <= max_size:
        return [text]
    # Too large: recurse into all children, text nodes included, so text that
    # sits directly in this element (or in a leaf tag) is not lost.
    chunks = []
    for child in element.children:
        chunks.extend(_chunk_element(child, max_size))
    return chunks


def _merge_text_chunks(vals: List[str], max_size: int) -> List[str]:
    combined_strings = []
    current_string = ""

    for s in vals:
        if not current_string:
            current_string = s
        elif len(current_string) + len(CHUNK_SEPARATOR) + len(s) <= max_size:
            current_string += CHUNK_SEPARATOR + s
        else:
            combined_strings.append(current_string)
            current_string = s

    if current_string:
        combined_strings.append(current_string)

    return combined_strings


def chunk_and_strip_html(raw_html: str, max_size: int) -> List[str]:
    soup = BeautifulSoup(raw_html, features="html.parser")

    for script in soup(["script", "style"]):
        script.extract()

    chunks = _chunk_element(soup, max_size)
    chunks = _merge_text_chunks(chunks, max_size)
    return chunks


def _markdown_blocks(markdown: str) -> List[str]:
    """Paragraphs of a Markdown text. A heading starts a new block."""
    blocks = []
    current: List[str] = []
    for line in markdown.splitlines():
        if not line.strip() or _MD_HEADING.match(line):
            if current:
                blocks.append("\n".join(current))
                current = []
        if line.strip():
            current.append(line.rstrip())
    if current:
        blocks.append("\n".join(current))
    return blocks


def chunk_markdown(markdown: str, max_size: int) -> List[str]:
    """Split Markdown at paragraphs into chunks of at most `max_size` chars.
    A paragraph that is too long is split at whitespace."""
    pieces = []
    for block in _markdown_blocks(markdown):
        pieces.extend([block] if len(block) <= max_size else _split_text(block, max_size))
    return _merge_text_chunks(pieces, max_size)
