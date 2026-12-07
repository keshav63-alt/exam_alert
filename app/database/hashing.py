"""
Deterministic hashing helpers for announcement deduplication.

content_hash      — SHA-256 of the extracted status + dates + title.
                    Changes when meaningful content changes.
canonical_url_hash — SHA-256 of the normalised source URL.
                    Used to find the same page across scans.

Both return 16-char hex strings (first 64 bits of SHA-256) — long enough
to avoid collisions across a small dataset, short enough to index cheaply.
"""

from __future__ import annotations

import hashlib
import json
from datetime import date


def _sha256_prefix(text: str, length: int = 16) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()[:length]


def content_hash(
    exam_code: str,
    exam_cycle: str | None,
    registration_status: str,
    registration_start: date | None,
    registration_deadline: date | None,
    exam_date: date | None,
    title: str | None,
) -> str:
    """
    Hash the semantic content of an announcement.
    Changing any of these fields produces a new hash → triggers an event.
    Fields not listed (e.g. confidence score) do not trigger changes.
    """
    payload = json.dumps({
        "exam_code": exam_code,
        "exam_cycle": exam_cycle or "",
        "registration_status": registration_status,
        "registration_start": str(registration_start) if registration_start else "",
        "registration_deadline": str(registration_deadline) if registration_deadline else "",
        "exam_date": str(exam_date) if exam_date else "",
        "title": (title or "").strip().lower(),
    }, sort_keys=True)
    return _sha256_prefix(payload)


def canonical_url_hash(url: str) -> str:
    """Hash a normalised source URL for deduplication."""
    return _sha256_prefix(url.strip().lower())


def source_content_hash(content: str) -> str:
    """Hash normalized fetched text so unchanged pages skip future Groq calls."""
    normalized = " ".join((content or "").split()).casefold()
    return _sha256_prefix(normalized, length=64)
