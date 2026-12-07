"""
Date validator.

Checks that extracted dates are:
- Parseable (already done by Pydantic, but we re-check logic here).
- Not in the past relative to today in Asia/Kolkata.
- Consistent with the current exam cycle (not an old year).
- Internally consistent (deadline >= start, exam_date >= deadline).

All comparisons use Asia/Kolkata timezone unless overridden in tests.

Rules:
- Never infer a missing date — missing is fine, wrong is not.
- Deadline extension is treated as an update if supported by new evidence.
- A deadline in the past does NOT reject the whole result — it may be
  useful for detecting stale announcements.
"""

from __future__ import annotations

from datetime import date, datetime, timezone
from zoneinfo import ZoneInfo

from app.core.logging import get_logger
from app.intelligence.schemas import ExtractionResult

log = get_logger(__name__)

_IST = ZoneInfo("Asia/Kolkata")

# How many years back/forward we consider plausible for exam dates.
_MAX_YEARS_PAST   = 1   # dates more than 1 year old are suspect
_MAX_YEARS_FUTURE = 3   # dates more than 3 years ahead are suspect


def _today_ist() -> date:
    """Return today's date in Asia/Kolkata."""
    return datetime.now(_IST).date()


def _is_plausible_date(d: date, today: date) -> tuple[bool, str]:
    """Check that a date is within reasonable bounds."""
    years_diff = (d.year - today.year)
    if years_diff < -_MAX_YEARS_PAST:
        return False, f"{d} is more than {_MAX_YEARS_PAST} year(s) in the past"
    if years_diff > _MAX_YEARS_FUTURE:
        return False, f"{d} is more than {_MAX_YEARS_FUTURE} years in the future"
    return True, "date is within plausible range"


def _cycle_year(cycle: str | None) -> int | None:
    """
    Extract the latest year from a cycle string.
    "2027"    -> 2027
    "2026-27" -> 2027  (academic year — take the later year)
    None      -> None
    """
    if not cycle:
        return None
    import re
    # Academic year format: "2026-27" or "26-27"
    academic = re.match(r"^(\d{2,4})-(\d{2,4})$", cycle.strip())
    if academic:
        part1, part2 = academic.group(1), academic.group(2)
        # Normalise short years: 27 -> 2027
        y1 = int(part1) if len(part1) == 4 else 2000 + int(part1)
        y2 = int(part2) if len(part2) == 4 else 2000 + int(part2)
        return max(y1, y2)
    # Plain 4-digit year: "2027"
    plain = re.search(r"\b(\d{4})\b", cycle)
    if plain:
        return int(plain.group(1))
    return None


def validate_dates(
    extraction: ExtractionResult,
    today: date | None = None,
) -> tuple[bool, str]:
    """
    Return (dates_ok: bool, reason: str).

    dates_ok=True  — all present dates are plausible and consistent.
    dates_ok=False — at least one date is impossible, stale, or inconsistent.

    Missing dates (None) are accepted — we never infer them.
    """
    today = today or _today_ist()
    issues: list[str] = []

    dates_to_check = {
        "registration_start":    extraction.registration_start,
        "registration_deadline": extraction.registration_deadline,
        "exam_date":             extraction.exam_date,
    }

    present_dates: dict[str, date] = {
        k: v for k, v in dates_to_check.items() if v is not None
    }

    # ── Plausibility check ────────────────────────────────────────────────────
    for field_name, d in present_dates.items():
        ok, reason = _is_plausible_date(d, today)
        if not ok:
            issues.append(f"{field_name}: {reason}")

    # ── Cycle-year consistency ────────────────────────────────────────────────
    cycle_year = _cycle_year(extraction.exam_cycle)
    if cycle_year:
        for field_name, d in present_dates.items():
            # Dates should be within ±1 year of the declared cycle year
            if abs(d.year - cycle_year) > 1:
                issues.append(
                    f"{field_name} year {d.year} inconsistent with "
                    f"cycle {extraction.exam_cycle}"
                )

    # ── Internal consistency ──────────────────────────────────────────────────
    start    = extraction.registration_start
    deadline = extraction.registration_deadline
    exam_dt  = extraction.exam_date

    if start and deadline and deadline < start:
        issues.append(
            f"registration_deadline {deadline} is before "
            f"registration_start {start}"
        )

    if deadline and exam_dt and exam_dt < deadline:
        issues.append(
            f"exam_date {exam_dt} is before "
            f"registration_deadline {deadline}"
        )

    if extraction.registration_status.value == "OPEN":
        if deadline and deadline < today:
            issues.append(f"OPEN claim has an expired deadline {deadline}")
        if start and start > today:
            issues.append(f"OPEN claim starts in the future on {start}")

    if issues:
        log.debug(
            "date_validator.fail exam=%s issues=%s",
            extraction.exam_code, issues,
        )
        return False, "; ".join(issues)

    if not present_dates:
        return True, "no dates extracted (acceptable)"

    return True, f"{len(present_dates)} date(s) validated"
