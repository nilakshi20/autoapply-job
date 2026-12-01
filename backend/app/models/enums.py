"""Allowed values for status / platform columns.

Stored as plain strings with CHECK constraints (easier to migrate than native
Postgres enums). Always use these classes instead of string literals.
"""
from enum import StrEnum


class Platform(StrEnum):
    # Discovery via official/public APIs
    GREENHOUSE = "greenhouse"
    LEVER = "lever"
    ASHBY = "ashby"
    ADZUNA = "adzuna"
    # Manual-only: no authorized API; you record applications yourself
    LINKEDIN = "linkedin"
    NAUKRI = "naukri"
    INDEED = "indeed"
    COMPANY_SITE = "company_site"
    OTHER = "other"


DISCOVERY_PLATFORMS = frozenset(
    {Platform.GREENHOUSE, Platform.LEVER, Platform.ASHBY, Platform.ADZUNA}
)
# Platforms tied to one company's job board (identifier = board token / slug)
ATS_PLATFORMS = frozenset({Platform.GREENHOUSE, Platform.LEVER, Platform.ASHBY})


class JobStatus(StrEnum):
    DISCOVERED = "discovered"
    MATCHED = "matched"
    NOT_RELEVANT = "not_relevant"
    CLOSED = "closed"


class ApplicationStatus(StrEnum):
    READY_TO_APPLY = "ready_to_apply"
    APPROVAL_REQUIRED = "approval_required"
    SUBMITTING = "submitting"   # claimed by a run; outcome not yet confirmed
    APPLIED = "applied"
    FAILED = "failed"           # confirmed NOT submitted
    SKIPPED = "skipped"         # you chose not to apply
    REJECTED = "rejected"
    INTERVIEW = "interview"
    OFFER = "offer"
    WITHDRAWN = "withdrawn"


# Statuses meaning an application really went out (applied_at must be set).
SUBMITTED_STATUSES = frozenset({
    ApplicationStatus.APPLIED, ApplicationStatus.REJECTED,
    ApplicationStatus.INTERVIEW, ApplicationStatus.OFFER,
    ApplicationStatus.WITHDRAWN,
})


class Actor(StrEnum):
    SYSTEM = "system"
    USER = "user"


class IdentityMatch(StrEnum):
    """How a discovered job was linked to its canonical job identity."""
    NEW = "new"
    EXACT = "exact"
    URL = "url"
    FUZZY = "fuzzy"


class MatchCategory(StrEnum):
    EXCELLENT = "excellent"
    GOOD = "good"
    MODERATE = "moderate"
    NOT_RELEVANT = "not_relevant"


class RunStatus(StrEnum):
    RUNNING = "running"
    SUCCEEDED = "succeeded"
    PARTIAL = "partial"
    FAILED = "failed"


def sql_in(column: str, enum_cls) -> str:
    """CHECK constraint SQL: column IN ('a', 'b', ...)."""
    values = ", ".join(f"'{v.value}'" for v in enum_cls)
    return f"{column} IN ({values})"
