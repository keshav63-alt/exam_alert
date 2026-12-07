"""
Exam configuration loader.

Reads app/exams/exams.yaml and exposes typed ExamConfig objects.
No exam-specific logic is hardcoded here — every exam is driven by YAML.

Usage:
    from app.exams.exam_config import get_active_exams, get_exam_by_code

    exams = get_active_exams()
    jee  = get_exam_by_code("JEE_MAIN")
"""

from __future__ import annotations

from functools import lru_cache
from pathlib import Path
from typing import Any

import yaml
from pydantic import BaseModel, Field, field_validator

from app.core.exceptions import ExamConfigError, UnknownExamError
from app.core.logging import get_logger

log = get_logger(__name__)

_YAML_PATH = Path(__file__).parent / "exams.yaml"


# ── Pydantic model ────────────────────────────────────────────────────────────

class ExamConfig(BaseModel):
    """Validated configuration for one exam."""

    code: str
    name: str
    aliases: list[str] = Field(default_factory=list)
    cycle: str                        # exam-specific cycle, e.g. "2027" or "2026-27"
    is_active: bool = True
    domains_reviewed: bool = False    # flip to true after manual verification

    official_domains: list[str]       # authoritative result / info pages
    application_domains: list[str]    # authoritative application portals

    routine_queries: list[str]        # used by manual focused scans
    full_queries: list[str]           # used by scheduled comprehensive scans

    @field_validator("code")
    @classmethod
    def _code_uppercase(cls, v: str) -> str:
        if v != v.upper():
            raise ValueError(f"Exam code must be UPPER_SNAKE_CASE, got '{v}'")
        return v

    @field_validator("official_domains", "application_domains")
    @classmethod
    def _non_empty_domains(cls, v: list[str]) -> list[str]:
        if not v:
            raise ValueError("Domain list must not be empty")
        for domain in v:
            if "/" in domain or domain.startswith("http"):
                raise ValueError(
                    f"Domain '{domain}' must be a bare hostname, not a URL"
                )
        return v

    @field_validator("routine_queries", "full_queries")
    @classmethod
    def _non_empty_queries(cls, v: list[str]) -> list[str]:
        if not v:
            raise ValueError("Query list must not be empty")
        return v

    # ── Helpers ───────────────────────────────────────────────────────────────

    def all_domains(self) -> list[str]:
        """Union of official and application domains (deduplicated)."""
        seen: set[str] = set()
        result: list[str] = []
        for d in self.official_domains + self.application_domains:
            if d not in seen:
                seen.add(d)
                result.append(d)
        return result

    def is_official_domain(self, url: str) -> bool:
        """
        Return True if the URL's hostname matches any official or application
        domain for this exam.

        Rules:
        - Exact match:    jeemain.nta.nic.in  matches  jeemain.nta.nic.in
        - Subdomain match: foo.nta.ac.in       matches  nta.ac.in
        - Rejects lookalikes: nta.ac.in.attacker.net does NOT match nta.ac.in
        """
        from urllib.parse import urlparse
        try:
            hostname = urlparse(url).hostname or ""
        except Exception:
            return False

        hostname = hostname.lower().rstrip(".")

        for domain in self.all_domains():
            domain = domain.lower().rstrip(".")
            if hostname == domain or hostname.endswith("." + domain):
                return True
        return False


# ── Loader ────────────────────────────────────────────────────────────────────

def _load_yaml() -> list[dict[str, Any]]:
    """Read and parse exams.yaml. Raises ExamConfigError on failure."""
    if not _YAML_PATH.exists():
        raise ExamConfigError(
            f"exams.yaml not found at {_YAML_PATH}. "
            "Cannot start without exam configuration."
        )
    try:
        with _YAML_PATH.open("r", encoding="utf-8") as fh:
            data = yaml.safe_load(fh)
    except yaml.YAMLError as exc:
        raise ExamConfigError(f"Failed to parse exams.yaml: {exc}") from exc

    if not isinstance(data, dict) or "exams" not in data:
        raise ExamConfigError(
            "exams.yaml must have a top-level 'exams:' list."
        )
    return data["exams"]


@lru_cache(maxsize=1)
def _load_all_exams() -> list[ExamConfig]:
    """
    Load all exams from YAML, validate each with Pydantic, and cache.
    Call reload_exams() to bust the cache (e.g. after adding a new exam).
    """
    raw_list = _load_yaml()
    exams: list[ExamConfig] = []
    errors: list[str] = []

    for raw in raw_list:
        code = raw.get("code", "<unknown>")
        try:
            exam = ExamConfig(**raw)
            exams.append(exam)
            log.debug("exam.loaded code=%s name=%s", exam.code, exam.name)
        except Exception as exc:
            errors.append(f"  Exam '{code}': {exc}")

    if errors:
        raise ExamConfigError(
            "One or more exam entries in exams.yaml are invalid:\n"
            + "\n".join(errors)
        )

    log.info("exam_config.loaded total=%d", len(exams))
    return exams


def reload_exams() -> None:
    """Bust the cache so the next call re-reads exams.yaml from disk."""
    _load_all_exams.cache_clear()
    log.info("exam_config.cache_cleared")


# ── Public API ────────────────────────────────────────────────────────────────

def get_all_exams() -> list[ExamConfig]:
    """Return all exams (active and inactive)."""
    return _load_all_exams()


def get_active_exams() -> list[ExamConfig]:
    """Return only exams with is_active=True."""
    return [e for e in _load_all_exams() if e.is_active]


def get_exam_by_code(code: str) -> ExamConfig:
    """
    Return the ExamConfig for the given code (case-insensitive).
    Raises UnknownExamError if not found.
    """
    code_upper = code.upper()
    for exam in _load_all_exams():
        if exam.code == code_upper:
            return exam
    raise UnknownExamError(code)


def find_exam_by_name(name: str) -> ExamConfig | None:
    """
    Case-insensitive search across code, name, and aliases.
    Returns the first match or None. Used by the conversational intent handler.
    """
    name_lower = name.lower().strip()
    for exam in _load_all_exams():
        if name_lower in exam.code.lower():
            return exam
        if name_lower in exam.name.lower():
            return exam
        for alias in exam.aliases:
            if name_lower in alias.lower():
                return exam
    return None
