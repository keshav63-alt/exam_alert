"""
Domain validator.

Checks whether a source URL's hostname matches the official or application
domains configured for the exam.

Rules:
- Exact hostname match:   nta.ac.in         matches  nta.ac.in
- Subdomain match:        jeemain.nta.nic.in matches  nta.nic.in
- Rejects lookalikes:     nta.ac.in.evil.net does NOT match nta.ac.in
- Schemes other than https are flagged (but not automatically rejected).
- Empty / malformed URLs are rejected.
"""

from __future__ import annotations

from urllib.parse import urlparse

from app.core.logging import get_logger
from app.exams.exam_config import ExamConfig

log = get_logger(__name__)


def validate_domain(url: str, exam: ExamConfig) -> tuple[bool, str]:
    """
    Return (is_official: bool, reason: str).

    is_official=True  — hostname matched an official or application domain.
    is_official=False — unknown domain; not authoritative for OPEN alerts.
    """
    if not url or not url.strip():
        return False, "empty URL"

    try:
        parsed = urlparse(url)
        hostname = (parsed.hostname or "").lower().strip(".")
    except Exception as exc:
        return False, f"URL parse error: {exc}"

    if not hostname:
        return False, "no hostname in URL"

    if parsed.scheme not in ("https", "http"):
        # Non-HTTP schemes are suspicious but we still check the hostname
        log.debug("domain_validator.non_http url=%s scheme=%s", url, parsed.scheme)

    # Check against every configured official and application domain
    for domain in exam.all_domains():
        domain = domain.lower().strip(".")
        if hostname == domain or hostname.endswith("." + domain):
            reason = f"hostname '{hostname}' matches configured domain '{domain}'"
            if parsed.scheme != "https":
                reason += " (non-HTTPS)"
            log.debug("domain_validator.ok url=%s domain=%s", url, domain)
            return True, reason

    reason = f"hostname '{hostname}' not in configured domains {exam.all_domains()}"
    log.debug("domain_validator.fail url=%s", url)
    return False, reason
