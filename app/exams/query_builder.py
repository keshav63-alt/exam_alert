"""
Query builder.

Generates Tavily search queries for each exam in routine (manual focused) and
full (automatic seven-day) scan modes. Queries are taken directly from exams.yaml so
no exam-specific logic is hardcoded here.

Usage:
    from app.exams.query_builder import build_queries, ScanMode

    queries = build_queries(exam, ScanMode.ROUTINE)
    all_q   = build_queries(exam, ScanMode.FULL)
"""

from __future__ import annotations

from enum import Enum

from app.exams.exam_config import ExamConfig


class ScanMode(str, Enum):
    ROUTINE = "routine"   # Manual scan: focused, lower volume
    FULL = "full"         # Automatic scan: broader, higher volume


def build_queries(exam: ExamConfig, mode: ScanMode) -> list[str]:
    """
    Return the list of search queries for the given exam and scan mode.

    Queries come directly from exams.yaml (routine_queries / full_queries).
    The cycle year is already embedded in each query string in the YAML,
    so no string substitution is needed here.

    Returns an empty list if the exam is inactive (callers should check
    exam.is_active before calling, but this is safe either way).
    """
    if not exam.is_active:
        return []

    if mode == ScanMode.ROUTINE:
        return list(exam.routine_queries)
    else:
        return list(exam.full_queries)


def build_all_queries(
    exams: list[ExamConfig],
    mode: ScanMode,
) -> dict[str, list[str]]:
    """
    Build queries for a list of exams.

    Returns a dict mapping exam_code -> list[query].
    Inactive exams are excluded.
    """
    return {
        exam.code: build_queries(exam, mode)
        for exam in exams
        if exam.is_active
    }
