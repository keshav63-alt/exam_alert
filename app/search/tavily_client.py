"""
Thin wrapper around the Tavily Python SDK.

Exposes two operations:
  search(query, depth)  — web search, returns a list of raw result dicts
  extract(url)          — fetch and extract full text from a single URL

Both methods handle Tavily errors and re-raise as TavilyError so callers
never need to import the Tavily SDK directly.
"""

from __future__ import annotations

from typing import Any

from app.core.exceptions import TavilyError
from app.core.logging import get_logger

log = get_logger(__name__)

# Max results per search call — keep low to control API costs.
_DEFAULT_MAX_RESULTS = 5


def _get_client():
    """
    Lazily import and construct the Tavily client.
    Avoids importing at module level so tests can monkeypatch settings
    before the client is built.
    """
    from app.config import settings
    from tavily import TavilyClient

    api_key = settings.require("TAVILY_API_KEY")
    return TavilyClient(api_key=api_key)


def search(
    query: str,
    depth: str = "basic",
    max_results: int = _DEFAULT_MAX_RESULTS,
) -> list[dict[str, Any]]:
    """
    Run a Tavily web search and return raw result dicts.

    depth: "basic" (faster, cheaper) or "advanced" (deeper crawl).
    Returns an empty list on API error rather than crashing the scan.
    """
    log.debug("tavily.search query=%r depth=%s", query[:80], depth)
    try:
        client = _get_client()
        response = client.search(
            query=query,
            search_depth=depth,
            max_results=max_results,
            include_answer=False,
            include_raw_content=False,
        )
        results = response.get("results", [])
        log.debug("tavily.search.ok results=%d", len(results))
        return results
    except Exception as exc:
        log.warning("tavily.search.error query=%r error=%s", query[:80], exc)
        raise TavilyError(f"Tavily search failed for query '{query[:60]}': {exc}") from exc


def extract(url: str) -> str:
    """
    Use Tavily extract to fetch and return the full text of a single URL.

    Returns an empty string if extraction fails (caller decides whether
    to skip the page or use the original snippet).
    """
    log.debug("tavily.extract url=%s", url)
    try:
        client = _get_client()
        response = client.extract(urls=[url])
        results = response.get("results", [])
        if results:
            text = results[0].get("raw_content", "") or ""
            log.debug("tavily.extract.ok url=%s chars=%d", url, len(text))
            return text
        log.debug("tavily.extract.empty url=%s", url)
        return ""
    except Exception as exc:
        log.warning("tavily.extract.error url=%s error=%s", url, exc)
        return ""   # extraction failure is non-fatal; caller uses snippet
