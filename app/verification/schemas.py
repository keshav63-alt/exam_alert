"""
Verification outcome schema.

VerificationOutcome is the return type of every validator and of the
composed verify() function. It carries the decision, reasons, and which
checks passed so the repository layer can store the full audit trail.
"""

from __future__ import annotations

from enum import Enum
from dataclasses import dataclass, field


class VerificationStatus(str, Enum):
    VERIFIED      = "VERIFIED"      # sufficient official-source + claim evidence
    NEEDS_REVIEW  = "NEEDS_REVIEW"  # relevant but evidence insufficient
    REJECTED      = "REJECTED"      # stale, irrelevant, misleading, or lookalike


@dataclass
class VerificationOutcome:
    """
    Result of running the full verification pipeline on one ExtractionResult.

    status:         the final verdict
    reasons:        human-readable list explaining the verdict
    domain_ok:      True if the source URL matched an official domain
    evidence_ok:    True if evidence snippets support the extracted status
    dates_ok:       True if all extracted dates are valid and current-cycle
    can_alert:      True only when status=VERIFIED and registration is OPEN
    """
    status: VerificationStatus
    reasons: list[str] = field(default_factory=list)
    domain_ok: bool = False
    evidence_ok: bool = False
    dates_ok: bool = False

    @property
    def can_alert(self) -> bool:
        """
        Only VERIFIED outcomes on a non-old-cycle OPEN announcement
        are allowed to trigger a Telegram alert.
        """
        return self.status == VerificationStatus.VERIFIED

    def summary(self) -> str:
        return (
            f"{self.status.value} "
            f"domain={self.domain_ok} evidence={self.evidence_ok} dates={self.dates_ok} "
            f"| {'; '.join(self.reasons[:2])}"
        )
