from typing import List, Optional
import requests
import os
from bs4 import BeautifulSoup, NavigableString
from bs4.element import PreformattedString

from llm_osint import cache_utils

MAX_LINK_LEN = 120
SCRAPE_TIMEOUT = 150
CHUNK_SEPARATOR = "\n\n"

FIRECRAWL_SCRAPE_URL = "https://api.firecrawl.dev/v2/scrape"


def _get_scrape_provider() -> str:
    return (os.environ.get("LLM_OSINT_SCRAPE_PROVIDER") or "scrapingbee").lower()


def _scrapingbee_scrape(url: str) -> str:
    resp = requests.get(
        url="https://app.scrapingbee.com/api/v1/",
        params={
            "api_key": os.environ["SCRAPINGBEE_API_KEY"],
            "url": url,
            "premium_proxy": "true",
            "country_code": "us",
        },
        timeout=SCRAPE_TIMEOUT,
    )
    resp.raise_for_status()
    return resp.text


def _firecrawl_scrape(url: str) -> str:
    # HTML (not markdown) is requested because the downstream chunking and
    # link extraction in chunk_and_strip_html work on raw HTML.
    resp = requests.post(
        FIRECRAWL_SCRAPE_URL,
        headers={
            "Authorization": f"Bearer {os.environ['FIRECRAWL_API_KEY']}",
            "Content-Type": "application/json",
        },
        json={"url": url, "formats": ["html"]},
        timeout=120,
    )
    resp.raise_for_status()
    data = resp.json()
    if not data.get("success"):
        raise RuntimeError(data.get("error") or f"Firecrawl scrape failed for {url}")
    return data["data"]["html"]


# Pages change slowly; re-fetch after 30 days.
@cache_utils.cache_func(ttl=30 * cache_utils.DAY)
def scrape_text(url: str, retries: int = 2) -> str:
    """Fetch the raw HTML of `url` through ScrapingBee or Firecrawl.

    The provider is read from LLM_OSINT_SCRAPE_PROVIDER ("scrapingbee", the
    default, or "firecrawl"). Raises on network errors and HTTP error codes,
    so an error page is never parsed as content or cached. Client errors
    (4xx, except 429) are not retried.
    """
    provider = _get_scrape_provider()
    if provider == "firecrawl":
        fetch = _firecrawl_scrape
    elif provider == "scrapingbee":
        fetch = _scrapingbee_scrape
    else:
        raise ValueError(f"Unknown scrape provider {provider!r}; use 'scrapingbee' or 'firecrawl'")
    for attempt in range(retries + 1):
        try:
            return fetch(url)
        except requests.RequestException as e:
            status = getattr(getattr(e, "response", None), "status_code", None)
            if attempt == retries or (status is not None and 400 <= status < 500 and status != 429):
                raise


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
