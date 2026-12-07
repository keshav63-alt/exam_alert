"""
Groq client for structured extraction and intent parsing.

extract_from_page()   — sends one CandidatePage to Groq, returns ExtractionResult
parse_intent()        — parses a Telegram message into a structured IntentResult

Both functions:
- Never call Groq if the input is clearly too thin to be useful.
- Validate all responses with Pydantic before returning.
- Raise GroqError only on hard failures; return a safe default on
  parse errors so a single bad page never crashes the whole scan.
"""

from __future__ import annotations

import json
import re
from typing import Any

from app.core.exceptions import GroqError
from app.core.logging import get_logger
from app.intelligence.prompts import (
    EXTRACTION_SYSTEM_PROMPT,
    INTENT_SYSTEM_PROMPT,
    build_extraction_prompt,
    build_intent_prompt,
)
from app.intelligence.schemas import (
    AnnouncementType,
    ExtractionResult,
    RegistrationStatus,
)
from app.search.schemas import CandidatePage

log = get_logger(__name__)

# Skip Groq call when content is shorter than this — nothing useful to extract.
_MIN_CONTENT_CHARS = 100

# Hard cap on content sent per call (prompt builder also truncates, but be safe).
_MAX_CONTENT_CHARS = 6000


def _get_groq_client():
    """Lazily build the Groq client so tests can monkeypatch settings first."""
    from groq import Groq
    from app.config import settings
    api_key = settings.require("GROQ_API_KEY")
    return Groq(api_key=api_key)


def _get_model() -> str:
    from app.config import settings
    return settings.groq_model or "qwen/qwen3.8-27b"


def _call_groq(system: str, user: str) -> str:
    """
    Make one Groq chat completion call and return the raw text response.
    Raises GroqError on API failure.
    """
    model = _get_model()
    log.debug("groq.call model=%s user_len=%d", model, len(user))
    try:
        client = _get_groq_client()
        response = client.chat.completions.create(
            model=model,
            messages=[
                {"role": "system", "content": system},
                {"role": "user",   "content": user},
            ],
            temperature=0.0,      # deterministic — we want facts, not creativity
            max_tokens=1024,
            response_format={"type": "json_object"},
        )
        text = response.choices[0].message.content or ""
        log.debug("groq.response len=%d", len(text))
        return text
    except Exception as exc:
        log.warning("groq.api_error error=%s", exc)
        raise GroqError(f"Groq API call failed: {exc}") from exc


def _parse_json_response(raw: str) -> dict[str, Any]:
    """
    Extract the JSON object from a Groq response string.
    Handles rare cases where the model wraps JSON in markdown fences.
    Raises ValueError if no valid JSON is found.
    """
    # Strip markdown fences if present
    text = raw.strip()
    fence_match = re.search(r"```(?:json)?\s*(\{.*?\})\s*```", text, re.DOTALL)
    if fence_match:
        text = fence_match.group(1)

    # Try the whole string first, then find the first {...} block
    try:
        return json.loads(text)
    except json.JSONDecodeError:
        obj_match = re.search(r"\{.*\}", text, re.DOTALL)
        if obj_match:
            return json.loads(obj_match.group())
        raise ValueError(f"No valid JSON found in Groq response: {raw[:200]}")


def _safe_extraction_default(exam_code: str, reason: str) -> ExtractionResult:
    """Return a safe UNKNOWN ExtractionResult when parsing fails."""
    log.warning("groq.extraction_fallback exam=%s reason=%s", exam_code, reason)
    return ExtractionResult(
        exam_code=exam_code,
        registration_status=RegistrationStatus.UNKNOWN,
        missing_fields=["all — extraction failed"],
        confidence_score=0.0,
    )


# ── Public API ────────────────────────────────────────────────────────────────

def extract_from_page(
    page: CandidatePage,
    exam_cycle: str,
    exam_name: str,
) -> ExtractionResult:
    """
    Send one CandidatePage to Groq and return a validated ExtractionResult.

    Returns a safe UNKNOWN result (never raises) if:
    - Content is too short to be useful.
    - Groq returns malformed JSON.
    - Pydantic validation fails.

    Only raises GroqError on hard API failures (network down, auth error).
    """
    content = page.content.strip()

    # Skip obviously thin pages — no point burning tokens
    if len(content) < _MIN_CONTENT_CHARS:
        log.debug(
            "groq.skip_thin exam=%s url=%s chars=%d",
            page.exam_code, page.url, len(content),
        )
        return _safe_extraction_default(page.exam_code, "content_too_short")

    user_prompt = build_extraction_prompt(
        exam_code=page.exam_code,
        exam_name=exam_name,
        exam_cycle=exam_cycle,
        page_title=page.title,
        page_url=page.url,
        page_content=content,
        max_content_chars=_MAX_CONTENT_CHARS,
    )

    log.info(
        "groq.extract exam=%s url=%s official=%s",
        page.exam_code, page.url, page.is_official,
    )

    try:
        raw = _call_groq(EXTRACTION_SYSTEM_PROMPT, user_prompt)
    except GroqError:
        raise  # hard API failure — let the caller decide

    try:
        data = _parse_json_response(raw)
    except (ValueError, json.JSONDecodeError) as exc:
        return _safe_extraction_default(page.exam_code, f"json_parse_error: {exc}")

    try:
        result = ExtractionResult(**data)
    except Exception as exc:
        return _safe_extraction_default(page.exam_code, f"schema_validation_error: {exc}")

    log.info("groq.extract.ok %s", result.summary())
    return result


def extract_all_pages(
    pages: list[CandidatePage],
    exam_cycle: str,
    exam_name: str,
    skip_unofficial_if_official_found: bool = True,
) -> list[ExtractionResult]:
    """
    Extract from a list of CandidatePage objects for one exam.

    If skip_unofficial_if_official_found=True and at least one official
    page already yields a verified OPEN result, unofficial pages are
    skipped to save tokens.
    """
    results: list[ExtractionResult] = []
    found_verified_open = False

    for page in pages:
        # Optimisation: skip unofficial pages once we have a confirmed OPEN
        if (
            skip_unofficial_if_official_found
            and found_verified_open
            and not page.is_official
        ):
            log.debug(
                "groq.skip_unofficial exam=%s url=%s",
                page.exam_code, page.url,
            )
            continue

        try:
            result = extract_from_page(page, exam_cycle=exam_cycle, exam_name=exam_name)
        except GroqError as exc:
            log.error(
                "groq.hard_error exam=%s url=%s error=%s",
                page.exam_code, page.url, exc,
            )
            # Record the failure as UNKNOWN and continue
            results.append(_safe_extraction_default(page.exam_code, str(exc)))
            continue

        results.append(result)

        if (
            page.is_official
            and result.registration_status == RegistrationStatus.OPEN
            and not result.is_old_cycle
        ):
            found_verified_open = True

    return results


# ── Intent parsing (used by Task 10) ─────────────────────────────────────────

def parse_intent(
    message: str,
    recent_context: str = "",
) -> dict[str, Any]:
    """
    Parse a Telegram message into a structured intent dict.
    Returns a safe {"intent": "OTHER"} dict on any failure.
    """
    if not message.strip():
        return {"intent": "OTHER", "confidence": 0.0}

    user_prompt = build_intent_prompt(message, recent_context)

    try:
        raw = _call_groq(INTENT_SYSTEM_PROMPT, user_prompt)
        data = _parse_json_response(raw)
        log.debug("groq.intent message=%r result=%s", message[:60], data)
        return data
    except Exception as exc:
        log.warning("groq.intent_error message=%r error=%s", message[:60], exc)
        return {"intent": "OTHER", "confidence": 0.0, "error": str(exc)}
