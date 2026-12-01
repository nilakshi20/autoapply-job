"""Store discovered postings, linking each to its canonical job identity."""
from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime
from decimal import Decimal
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.orm import Session

from app.models import Application, Job
from app.models.enums import IdentityMatch, JobStatus, Platform
from app.services.dedup_service import resolve_identity
from app.utils.normalize import canonicalize_url, role_signature


@dataclass
class JobPosting:
    """Common shape every source integration (Phase C) converts its data into."""
    source: Platform
    source_job_id: str
    title: str
    company_name: str
    job_url: str
    location: str | None = None
    description: str | None = None
    apply_url: str | None = None
    work_mode: str | None = None
    salary_min: Decimal | None = None
    salary_max: Decimal | None = None
    salary_currency: str | None = None
    salary_text: str | None = None
    experience_min_years: Decimal | None = None
    experience_max_years: Decimal | None = None
    posted_at: datetime | None = None
    job_source_id: int | None = None
    company_id: int | None = None
    raw: dict[str, Any] | None = field(default=None, repr=False)


@dataclass(frozen=True)
class IngestResult:
    job: Job
    created: bool
    identity_match: IdentityMatch
    is_duplicate: bool      # another posting of the same opening already exists
    already_applied: bool   # an application exists for this opening -> never apply


_MUTABLE = ("title", "company_name", "location", "work_mode", "job_url", "apply_url",
            "description", "salary_min", "salary_max", "salary_currency", "salary_text",
            "experience_min_years", "experience_max_years", "posted_at", "raw")


def _has_application(db: Session, user_id: int, identity_id: int) -> bool:
    return db.scalar(select(func.count()).select_from(Application).where(
        Application.user_id == user_id, Application.job_identity_id == identity_id)) > 0


def ingest_job(db: Session, user_id: int, posting: JobPosting) -> IngestResult:
    """Insert or refresh a posting. Does not commit; the caller owns the transaction."""
    source = Platform(posting.source)
    existing = db.scalar(select(Job).where(
        Job.user_id == user_id, Job.source == source,
        Job.source_job_id == posting.source_job_id))
    if existing:
        # Seen before: refresh details, keep its identity (identity is stable).
        for name in _MUTABLE:
            value = getattr(posting, name)
            if value is not None:
                setattr(existing, name, value)
        existing.canonical_url = canonicalize_url(existing.job_url)
        existing.last_seen_at = func.now()
        if existing.status == JobStatus.CLOSED:
            existing.status = JobStatus.DISCOVERED.value  # posting is back
        db.flush()
        return IngestResult(existing, False, IdentityMatch(existing.identity_match),
                            existing.duplicate_of_job_id is not None,
                            _has_application(db, user_id, existing.job_identity_id))

    sig = role_signature(posting.company_name, posting.title, posting.location)
    canonical = canonicalize_url(posting.job_url)
    resolution = resolve_identity(db, user_id, sig, canonical_url=canonical,
                                  description=posting.description,
                                  source_id=posting.job_source_id)
    first_job_id = db.scalar(
        select(func.min(Job.id)).where(Job.job_identity_id == resolution.identity.id))

    values = {name: getattr(posting, name) for name in _MUTABLE}
    values.update(
        user_id=user_id, source=source.value, source_job_id=posting.source_job_id,
        job_source_id=posting.job_source_id, company_id=posting.company_id,
        canonical_url=canonical, job_identity_id=resolution.identity.id,
        identity_match=resolution.match.value,
        identity_match_score=resolution.score, duplicate_of_job_id=first_job_id,
    )
    job_id = db.scalar(
        pg_insert(Job).values(**values)
        .on_conflict_do_nothing(constraint="uq_jobs_user_source_job")
        .returning(Job.id))
    if job_id is None:  # inserted concurrently by another run: treat as existing
        return ingest_job(db, user_id, posting)

    job = db.get(Job, job_id)
    return IngestResult(job, True, resolution.match, first_job_id is not None,
                        _has_application(db, user_id, resolution.identity.id))
