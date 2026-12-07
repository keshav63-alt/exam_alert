"""
Tests for Task 4: Tavily client wrapper and search extractor.
All Tavily API calls are mocked — no live credentials required.
"""

from __future__ import annotations

import pytest
from unittest.mock import MagicMock, patch


# ── Helpers ───────────────────────────────────────────────────────────────────

def _make_raw_result(
    url: str,
    title: str = "Test Page",
    content: str = "x" * 300,
    score: float = 0.9,
    published_date: str = "",
) -> dict:
    return {
        "url": url,
        "title": title,
        "content": content,
        "score": score,
        "published_date": published_date,
    }


def _jee_exam():
    from app.exams.exam_config import get_exam_by_code
    return get_exam_by_code("JEE_MAIN")


# ── CandidatePage schema ──────────────────────────────────────────────────────

class TestCandidatePage:

    def test_valid_page_constructs(self):
        from app.search.schemas import CandidatePage
        page = CandidatePage(
            exam_code="JEE_MAIN",
            url="https://jeemain.nta.nic.in/notice",
            domain="jeemain.nta.nic.in",
            title="JEE Main 2027",
            content="Registration is open for JEE Main 2027. " * 10,
            is_official=True,
        )
        assert page.exam_code == "JEE_MAIN"
        assert page.is_official is True

    def test_exam_code_uppercased(self):
        from app.search.schemas import CandidatePage
        page = CandidatePage(
            exam_code="jee_main",
            url="https://nta.ac.in/page",
            domain="nta.ac.in",
        )
        assert page.exam_code == "JEE_MAIN"

    def test_domain_lowercased(self):
        from app.search.schemas import CandidatePage
        page = CandidatePage(
            exam_code="JEE_MAIN",
            url="https://NTA.AC.IN/page",
            domain="NTA.AC.IN",
        )
        assert page.domain == "nta.ac.in"

    def test_empty_url_raises(self):
        from app.search.schemas import CandidatePage
        from pydantic import ValidationError
        with pytest.raises(ValidationError):
            CandidatePage(exam_code="JEE_MAIN", url="  ", domain="nta.ac.in")

    def test_content_sufficient(self):
        from app.search.schemas import CandidatePage
        page = CandidatePage(
            exam_code="JEE_MAIN",
            url="https://nta.ac.in/page",
            domain="nta.ac.in",
            content="a" * 200,
        )
        assert page.is_content_sufficient(200) is True
        assert page.is_content_sufficient(201) is False

    def test_content_preview_truncates(self):
        from app.search.schemas import CandidatePage
        page = CandidatePage(
            exam_code="JEE_MAIN",
            url="https://nta.ac.in/page",
            domain="nta.ac.in",
            content="hello world " * 20,
        )
        preview = page.content_preview(20)
        assert len(preview) <= 21   # 20 chars + "…"
        assert preview.endswith("…")


# ── URL normalisation ─────────────────────────────────────────────────────────

class TestUrlNormalisation:

    def test_strips_utm_params(self):
        from app.search.extractor import _normalise_url
        url = "https://nta.ac.in/page?utm_source=google&utm_campaign=x"
        result = _normalise_url(url)
        assert "utm_source" not in result
        assert "utm_campaign" not in result

    def test_strips_fbclid(self):
        from app.search.extractor import _normalise_url
        url = "https://nta.ac.in/page?fbclid=abc123&id=5"
        result = _normalise_url(url)
        assert "fbclid" not in result
        assert "id=5" in result    # non-tracking param preserved

    def test_strips_trailing_slash(self):
        from app.search.extractor import _normalise_url
        assert _normalise_url("https://nta.ac.in/page/") == "https://nta.ac.in/page"

    def test_lowercases_host(self):
        from app.search.extractor import _normalise_url
        result = _normalise_url("https://NTA.AC.IN/Page")
        assert result.startswith("https://nta.ac.in/")

    def test_strips_fragment(self):
        from app.search.extractor import _normalise_url
        result = _normalise_url("https://nta.ac.in/page#section1")
        assert "#" not in result

    def test_empty_url_returned_as_is(self):
        from app.search.extractor import _normalise_url
        result = _normalise_url("  ")
        assert result == ""


# ── Tavily client wrapper ─────────────────────────────────────────────────────

class TestTavilyClient:

    def test_search_returns_results(self):
        """search() returns the results list from the Tavily SDK response."""
        from app.search import tavily_client

        mock_client = MagicMock()
        mock_client.search.return_value = {
            "results": [
                _make_raw_result("https://nta.ac.in/jee"),
                _make_raw_result("https://jeemain.nta.nic.in/notice"),
            ]
        }

        with patch.object(tavily_client, "_get_client", return_value=mock_client):
            results = tavily_client.search("JEE Main 2027 registration")

        assert len(results) == 2
        assert results[0]["url"] == "https://nta.ac.in/jee"

    def test_search_raises_tavily_error_on_exception(self):
        """search() wraps SDK exceptions in TavilyError."""
        from app.search import tavily_client
        from app.core.exceptions import TavilyError

        mock_client = MagicMock()
        mock_client.search.side_effect = RuntimeError("API limit exceeded")

        with patch.object(tavily_client, "_get_client", return_value=mock_client):
            with pytest.raises(TavilyError):
                tavily_client.search("any query")

    def test_extract_returns_text(self):
        """extract() returns raw_content from the first result."""
        from app.search import tavily_client

        mock_client = MagicMock()
        mock_client.extract.return_value = {
            "results": [{"raw_content": "Full page text here"}]
        }

        with patch.object(tavily_client, "_get_client", return_value=mock_client):
            text = tavily_client.extract("https://nta.ac.in/jee")

        assert text == "Full page text here"

    def test_extract_returns_empty_string_on_failure(self):
        """extract() returns '' on any error (non-fatal)."""
        from app.search import tavily_client

        mock_client = MagicMock()
        mock_client.extract.side_effect = RuntimeError("network error")

        with patch.object(tavily_client, "_get_client", return_value=mock_client):
            text = tavily_client.extract("https://nta.ac.in/jee")

        assert text == ""

    def test_extract_returns_empty_when_no_results(self):
        """extract() returns '' when Tavily returns empty results."""
        from app.search import tavily_client

        mock_client = MagicMock()
        mock_client.extract.return_value = {"results": []}

        with patch.object(tavily_client, "_get_client", return_value=mock_client):
            text = tavily_client.extract("https://nta.ac.in/jee")

        assert text == ""


# ── Extractor pipeline ────────────────────────────────────────────────────────

class TestExtractor:

    def _mock_search(self, results_per_query: list[dict]):
        """Return a mock tavily_client.search that yields results once."""
        from app.search import extractor
        call_count = [0]

        def _search(query, depth="basic", max_results=5):
            idx = call_count[0]
            call_count[0] += 1
            if idx < len(results_per_query):
                return results_per_query[idx]
            return []

        return patch.object(extractor.tavily_client, "search", side_effect=_search)

    def test_official_domain_pages_flagged(self):
        """Pages on official domains are marked is_official=True."""
        from app.search.extractor import search_exam
        from app.exams.query_builder import ScanMode
        from app.search import extractor

        exam = _jee_exam()
        fake_results = [
            _make_raw_result("https://jeemain.nta.nic.in/notice2027"),
            _make_raw_result("https://sarkariresult.com/jee2027"),
        ]

        with patch.object(extractor.tavily_client, "search", return_value=fake_results):
            candidates = search_exam(exam, ScanMode.ROUTINE)

        official = [p for p in candidates if p.is_official]
        unofficial = [p for p in candidates if not p.is_official]
        assert len(official) >= 1
        assert any("jeemain.nta.nic.in" in p.url for p in official)
        assert any("sarkariresult.com" in p.url for p in unofficial)

    def test_duplicate_urls_deduplicated(self):
        """The same URL returned from two queries appears only once."""
        from app.search.extractor import search_exam
        from app.exams.query_builder import ScanMode
        from app.search import extractor

        exam = _jee_exam()
        # Return the same URL from every query call
        dup_result = [_make_raw_result("https://jeemain.nta.nic.in/notice")]

        with patch.object(extractor.tavily_client, "search", return_value=dup_result):
            candidates = search_exam(exam, ScanMode.ROUTINE)

        urls = [p.url for p in candidates]
        assert len(urls) == len(set(urls)), "Duplicate URLs found in candidates"

    def test_already_seen_urls_skipped(self):
        """URLs in already_seen_urls set are skipped entirely."""
        from app.search.extractor import search_exam, _normalise_url
        from app.exams.query_builder import ScanMode
        from app.search import extractor

        exam = _jee_exam()
        url = "https://jeemain.nta.nic.in/notice"
        already_seen = {_normalise_url(url)}
        fake_results = [_make_raw_result(url)]

        with patch.object(extractor.tavily_client, "search", return_value=fake_results):
            candidates = search_exam(exam, ScanMode.ROUTINE, already_seen_urls=already_seen)

        assert all(p.url != _normalise_url(url) for p in candidates)

    def test_thin_snippet_triggers_extract(self):
        """A snippet shorter than the threshold triggers tavily_client.extract()."""
        from app.search.extractor import search_exam
        from app.exams.query_builder import ScanMode
        from app.search import extractor

        exam = _jee_exam()
        # 50-char snippet — below 200-char threshold
        thin_result = [_make_raw_result(
            "https://jeemain.nta.nic.in/short",
            content="Short snippet. " * 3,   # ~45 chars
        )]
        full_text = "Full registration details for JEE Main 2027. " * 10

        with patch.object(extractor.tavily_client, "search", return_value=thin_result), \
             patch.object(extractor.tavily_client, "extract", return_value=full_text) as mock_extract:
            candidates = search_exam(exam, ScanMode.ROUTINE)

        mock_extract.assert_called_once()
        assert any(p.extracted for p in candidates)

    def test_sufficient_snippet_skips_extract(self):
        """A snippet over the threshold does NOT trigger extract()."""
        from app.search.extractor import search_exam
        from app.exams.query_builder import ScanMode
        from app.search import extractor

        exam = _jee_exam()
        fat_result = [_make_raw_result(
            "https://nta.ac.in/jee",
            content="Detailed content about JEE Main 2027 registration. " * 10,
        )]

        with patch.object(extractor.tavily_client, "search", return_value=fat_result), \
             patch.object(extractor.tavily_client, "extract") as mock_extract:
            candidates = search_exam(exam, ScanMode.ROUTINE)

        mock_extract.assert_not_called()

    def test_empty_content_after_extract_skipped(self):
        """Pages with no usable content even after extraction are dropped."""
        from app.search.extractor import search_exam
        from app.exams.query_builder import ScanMode
        from app.search import extractor

        exam = _jee_exam()
        empty_result = [_make_raw_result(
            "https://nta.ac.in/empty",
            content="",   # empty snippet
        )]

        with patch.object(extractor.tavily_client, "search", return_value=empty_result), \
             patch.object(extractor.tavily_client, "extract", return_value=""):
            candidates = search_exam(exam, ScanMode.ROUTINE)

        assert all("nta.ac.in/empty" not in p.url for p in candidates)

    def test_official_pages_sorted_first(self):
        """Official pages appear before unofficial pages in the result."""
        from app.search.extractor import search_exam
        from app.exams.query_builder import ScanMode
        from app.search import extractor

        exam = _jee_exam()
        # unofficial first in raw results, official second
        fake_results = [
            _make_raw_result("https://sarkariresult.com/jee", score=0.95),
            _make_raw_result("https://jeemain.nta.nic.in/notice2027", score=0.80),
        ]

        with patch.object(extractor.tavily_client, "search", return_value=fake_results):
            candidates = search_exam(exam, ScanMode.ROUTINE)

        if len(candidates) >= 2:
            assert candidates[0].is_official is True

    def test_max_candidates_cap_respected(self):
        """Result list never exceeds _MAX_CANDIDATES_PER_EXAM."""
        from app.search.extractor import search_exam, _MAX_CANDIDATES_PER_EXAM
        from app.exams.query_builder import ScanMode
        from app.search import extractor

        exam = _jee_exam()
        # Return many unique results
        many_results = [
            _make_raw_result(f"https://nta.ac.in/page{i}")
            for i in range(50)
        ]

        with patch.object(extractor.tavily_client, "search", return_value=many_results):
            candidates = search_exam(exam, ScanMode.ROUTINE)

        assert len(candidates) <= _MAX_CANDIDATES_PER_EXAM

    def test_inactive_exam_returns_empty(self):
        """An inactive exam returns [] without calling Tavily."""
        from app.search.extractor import search_exam
        from app.exams.query_builder import ScanMode
        from app.search import extractor
        from app.exams.exam_config import ExamConfig

        # Build a minimal inactive exam
        inactive = ExamConfig(
            code="FAKE_INACTIVE",
            name="Fake",
            cycle="2027",
            is_active=False,
            official_domains=["fake.gov.in"],
            application_domains=["fake.gov.in"],
            routine_queries=["fake 2027"],
            full_queries=["fake 2027 full"],
        )

        with patch.object(extractor.tavily_client, "search") as mock_search:
            candidates = search_exam(inactive, ScanMode.ROUTINE)

        mock_search.assert_not_called()
        assert candidates == []

    def test_search_all_exams_returns_dict_per_exam(self):
        """search_all_exams() returns a dict keyed by exam_code."""
        from app.search.extractor import search_all_exams
        from app.exams.exam_config import get_active_exams
        from app.exams.query_builder import ScanMode
        from app.search import extractor

        exams = get_active_exams()
        fake_result = [_make_raw_result("https://nta.ac.in/jee")]

        with patch.object(extractor.tavily_client, "search", return_value=fake_result):
            all_results = search_all_exams(exams, ScanMode.ROUTINE)

        assert set(all_results.keys()) == {e.code for e in exams}

    def test_tavily_error_per_query_does_not_crash_exam(self):
        """A TavilyError on one query is logged and skipped; others proceed."""
        from app.search.extractor import search_exam
        from app.exams.query_builder import ScanMode
        from app.search import extractor
        from app.core.exceptions import TavilyError

        exam = _jee_exam()
        call_count = [0]

        def _flaky_search(query, depth="basic", max_results=5):
            call_count[0] += 1
            if call_count[0] == 1:
                raise TavilyError("rate limited")
            return [_make_raw_result("https://nta.ac.in/jee")]

        with patch.object(extractor.tavily_client, "search", side_effect=_flaky_search):
            candidates = search_exam(exam, ScanMode.ROUTINE)

        # Should not raise; may have results from later queries
        assert isinstance(candidates, list)


# ── Live smoke test (requires TAVILY_API_KEY) ─────────────────────────────────

@pytest.mark.integration
class TestTavilyLive:

    def test_live_search_jee_main(self):
        """Live Tavily search returns at least one result for JEE Main."""
        from app.search import tavily_client
        results = tavily_client.search("JEE Main 2027 registration open", max_results=3)
        assert isinstance(results, list)
        assert len(results) >= 1
        assert "url" in results[0]

    def test_live_extractor_jee_main(self):
        """Live extractor returns CandidatePage objects for JEE Main."""
        from app.search.extractor import search_exam
        from app.exams.exam_config import get_exam_by_code
        from app.exams.query_builder import ScanMode

        exam = get_exam_by_code("JEE_MAIN")
        # Use only the first routine query to keep API cost low
        from unittest.mock import patch
        from app.search import extractor
        first_query_only = exam.routine_queries[:1]

        with patch.object(
            extractor, "build_queries", return_value=first_query_only
        ):
            candidates = search_exam(exam, ScanMode.ROUTINE)

        assert isinstance(candidates, list)
        if candidates:
            from app.search.schemas import CandidatePage
            assert all(isinstance(p, CandidatePage) for p in candidates)
            assert all(p.exam_code == "JEE_MAIN" for p in candidates)
            assert all(p.url for p in candidates)
