"""
Search extractor.

For each exam, runs the configured Tavily queries and returns a
deduplicated list of CandidatePage objects ready for the Groq layer.

Pipeline per exam:
  1. Iterate queries (routine or full mode)
  2. Call Tavily search for each query
  3. Normalise and deduplicate URLs
  4. Flag official vs unofficial pages
  5. For short snippets, call Tavily extract() to get full content
  6. Skip pages whose content is clearly too thin to be useful
  7. Return CandidatePage list (capped at MAX_CANDIDATES_PER_EXAM)
"""

from __future__ import annotations

from urllib.parse import urlencode, urlparse, urlunparse, parse_qs

from app.core.exceptions import TavilyError
from app.core.logging import get_logger
from app.exams.exam_config import ExamConfig
from app.exams.query_builder import ScanMode, build_queries
from app.search import tavily_client
from app.search.schemas import CandidatePage

log = get_logger(__name__)

# A snippet this short triggers a Tavily extract() call.
_SNIPPET_MIN_CHARS = 200

# Hard cap on candidates returned per exam to control Groq token usage.
_MAX_CANDIDATES_PER_EXAM = 10

# URL query parameters that are tracking/session noise — strip them.
_STRIP_PARAMS = {
    "utm_source", "utm_medium", "utm_campaign", "utm_term", "utm_content",
    "fbclid", "gclid", "ref", "source", "sid", "sessionid",
}


def _normalise_url(url: str) -> str:
    """
    Strip tracking query parameters and normalise the URL for deduplication.
    Lowercase scheme+host, strip trailing slash, keep meaningful params.
    """
    url = url.strip()
    if not url:
        return ""
    try:
        parsed = urlparse(url)
        # keep only non-tracking query params
        clean_params = {
            k: v for k, v in parse_qs(parsed.query, keep_blank_values=False).items()
            if k.lower() not in _STRIP_PARAMS
        }
        clean_query = urlencode(
            {k: v[0] for k, v in clean_params.items()}, quote_via=lambda s, *a, **kw: s
        ) if clean_params else ""
        normalised = urlunparse((
            parsed.scheme.lower(),
            parsed.netloc.lower(),
            parsed.path.rstrip("/") or "/",
            parsed.params,
            clean_query,
            "",   # strip fragment
        ))
        return normalised
    except Exception:
        return url.strip().rstrip("/")


def _extract_domain(url: str) -> str:
    """Return just the hostname from a URL."""
    try:
        return urlparse(url).hostname or ""
    except Exception:
        return ""


def _parse_published_at(raw: dict) -> None:
    """
    Try to extract a publication datetime from a Tavily result dict.
    Tavily sometimes includes 'published_date' as an ISO string.
    Returns None if unavailable or unparseable.
    """
    from datetime import datetime, timezone
    raw_date = raw.get("published_date") or raw.get("publishedDate") or ""
    if not raw_date:
        return None
    try:
        dt = datetime.fromisoformat(raw_date.replace("Z", "+00:00"))
        return dt
    except Exception:
        return None


def search_exam(
    exam: ExamConfig,
    mode: ScanMode,
    already_seen_urls: set[str] | None = None,
) -> list[CandidatePage]:
    """
    Run all queries for one exam and return deduplicated CandidatePage objects.

    already_seen_urls: normalised URLs processed in a previous scan.
      Pass them in to skip unchanged pages and save API calls.
    """
    if not exam.is_active:
        return []

    already_seen_urls = already_seen_urls or set()
    queries = build_queries(exam, mode)
    seen_normalised: set[str] = set()
    candidates: list[CandidatePage] = []

    log.info(
        "extractor.start exam=%s mode=%s queries=%d",
        exam.code, mode.value, len(queries),
    )

    for query in queries:
        try:
            results = tavily_client.search(query, depth="basic")
        except TavilyError as exc:
            log.warning("extractor.search_error exam=%s query=%r error=%s",
                        exam.code, query[:60], exc)
            continue

        for raw in results:
            url = raw.get("url", "").strip()
            if not url:
                continue

            norm = _normalise_url(url)

            # skip if already processed this URL in this run or a prior scan
            if norm in seen_normalised or norm in already_seen_urls:
                log.debug("extractor.skip_seen url=%s", norm)
                continue
            seen_normalised.add(norm)

            domain = _extract_domain(url)
            is_official = exam.is_official_domain(url)
            snippet = raw.get("content", "") or ""
            title = raw.get("title", "") or ""
            score = float(raw.get("score", 0.0))
            published_at = _parse_published_at(raw)

            # Upgrade thin snippets with full page extraction
            extracted = False
            if len(snippet.strip()) < _SNIPPET_MIN_CHARS:
                log.debug("extractor.extracting url=%s snippet_len=%d", url, len(snippet))
                full_text = tavily_client.extract(url)
                if full_text:
                    snippet = full_text
                    extracted = True

            # Skip pages with no usable content even after extraction
            if len(snippet.strip()) < 50:
                log.debug("extractor.skip_empty url=%s", url)
                continue

            page = CandidatePage(
                exam_code=exam.code,
                url=norm,
                domain=domain,
                title=title,
                content=snippet,
                is_official=is_official,
                source_published_at=published_at,
                score=score,
                extracted=extracted,
            )
            candidates.append(page)
            log.debug(
                "extractor.candidate exam=%s url=%s official=%s chars=%d",
                exam.code, norm, is_official, len(snippet),
            )

            if len(candidates) >= _MAX_CANDIDATES_PER_EXAM:
                log.info(
                    "extractor.cap_reached exam=%s cap=%d",
                    exam.code, _MAX_CANDIDATES_PER_EXAM,
                )
                break

        if len(candidates) >= _MAX_CANDIDATES_PER_EXAM:
            break

    # Sort: official pages first, then by Tavily score descending
    candidates.sort(key=lambda p: (not p.is_official, -p.score))

    log.info(
        "extractor.done exam=%s candidates=%d official=%d",
        exam.code,
        len(candidates),
        sum(1 for p in candidates if p.is_official),
    )
    return candidates


def search_all_exams(
    exams: list[ExamConfig],
    mode: ScanMode,
    already_seen_urls: set[str] | None = None,
) -> dict[str, list[CandidatePage]]:
    """
    Run search_exam() for every exam in the list.
    Returns a dict mapping exam_code -> list[CandidatePage].
    """
    already_seen_urls = already_seen_urls or set()
    results: dict[str, list[CandidatePage]] = {}

    for exam in exams:
        pages = search_exam(exam, mode, already_seen_urls=already_seen_urls)
        results[exam.code] = pages

    return results
