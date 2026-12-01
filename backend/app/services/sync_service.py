"""Fetch jobs from sources and store them (deduplicated) in the database.

Failure isolation: one source failing never stops the others, and one bad
posting never stops the rest of its source.
"""
from __future__ import annotations

import logging
import time
from dataclasses import asdict, dataclass
from datetime import datetime, timezone

from sqlalchemy import func, or_, select, update
from sqlalchemy.orm import Session

from app.integrations import HttpClient, SourceError, get_adapter
from app.models import Company, Job, JobSource, Profile
from app.models.enums import JobStatus, Platform
from app.services.job_service import ingest_job

log = logging.getLogger(__name__)

MAX_ADZUNA_QUERIES = 20


@dataclass
class SyncResult:
    source_id: int
    platform: str
    identifier: str
    ok: bool = False
    fetched: int = 0
    created: int = 0
    updated: int = 0
    duplicates: int = 0        # new postings of an opening already seen elsewhere
    already_applied: int = 0   # postings of openings you've applied to
    skipped: int = 0           # unusable postings (e.g. no title)
    closed: int = 0            # gone from the board since the last sync
    error: str | None = None
    seconds: float = 0.0

    def as_dict(self) -> dict:
        return asdict(self)


def _now() -> datetime:
    return datetime.now(timezone.utc)


def adzuna_queries(db: Session, source: JobSource) -> list[dict]:
    """The source's own query, or your profile's target roles x preferred locations."""
    cfg = source.config or {}
    if cfg.get("what"):
        return [{"what": cfg["what"], "where": cfg.get("where")}]
    profile = db.scalar(select(Profile).where(Profile.user_id == source.user_id))
    roles = profile.target_roles if profile else []
    locations = [cfg["where"]] if cfg.get("where") else \
        (profile.preferred_locations if profile and profile.preferred_locations else [None])
    return [{"what": r, "where": loc} for r in roles for loc in locations][:MAX_ADZUNA_QUERIES]


def sync_source(db: Session, source: JobSource, http: HttpClient) -> SyncResult:
    """Fetch and store one source. Commits. Never raises for source problems."""
    started = time.monotonic()
    result = SyncResult(source.id, source.platform, source.identifier)
    source_id, user_id = source.id, source.user_id

    source.last_attempt_at = _now()
    db.commit()

    try:
        adapter = get_adapter(source.platform)
        config = dict(source.config or {})
        if source.platform == Platform.ADZUNA:
            config["queries"] = adzuna_queries(db, source)
        company_name = source.company.name if source.company else None
        postings = adapter.fetch(http, source.identifier, config, company_name)
    except SourceError as e:
        return _fail(db, source_id, result, str(e), started)
    except Exception as e:  # bug or unexpected data: record it, keep going
        log.exception("Unexpected error syncing source %s", source_id)
        return _fail(db, source_id, result, f"Unexpected error: {type(e).__name__}: {e}", started)

    result.fetched = len(postings)
    snapshot_time = db.scalar(select(func.now()))  # this transaction's timestamp
    for posting in postings:
        posting.job_source_id = source_id
        posting.company_id = source.company_id
        try:
            with db.begin_nested():
                r = ingest_job(db, user_id, posting)
        except Exception as e:
            result.skipped += 1
            log.warning("Skipped %s posting %s: %s", source.platform,
                        posting.source_job_id, e)
            continue
        if r.created:
            result.created += 1
            result.duplicates += r.is_duplicate
        else:
            result.updated += 1
        result.already_applied += r.already_applied

    if adapter.full_snapshot:
        result.closed = db.execute(
            update(Job)
            .where(Job.job_source_id == source_id, Job.last_seen_at < snapshot_time,
                   Job.status.in_([JobStatus.DISCOVERED.value, JobStatus.MATCHED.value]))
            .values(status=JobStatus.CLOSED.value)
        ).rowcount

    source.last_success_at = _now()
    source.last_error = None
    source.consecutive_failures = 0
    db.commit()
    result.ok = True
    result.seconds = round(time.monotonic() - started, 2)
    log.info("Synced %s/%s: %s", source.platform, source.identifier, result.as_dict())
    return result


def _fail(db: Session, source_id: int, result: SyncResult, message: str,
          started: float) -> SyncResult:
    db.rollback()
    source = db.get(JobSource, source_id)
    source.last_error = message[:1000]
    source.consecutive_failures += 1
    db.commit()
    result.error = message
    result.seconds = round(time.monotonic() - started, 2)
    log.warning("Sync failed for source %s: %s", source_id, message)
    return result


def enabled_sources(db: Session, user_id: int) -> list[JobSource]:
    """Enabled sources whose company (if any) is also enabled."""
    return list(db.scalars(
        select(JobSource).outerjoin(Company, JobSource.company_id == Company.id)
        .where(JobSource.user_id == user_id, JobSource.enabled.is_(True),
               or_(JobSource.company_id.is_(None), Company.enabled.is_(True)))
        .order_by(JobSource.id)))


def sync_all(db: Session, user_id: int, http: HttpClient) -> list[SyncResult]:
    return [sync_source(db, s, http) for s in enabled_sources(db, user_id)]
