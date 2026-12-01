"""Application lifecycle with hard duplicate protection.

Guarantees (each enforced by the database, not just by Python):
- One application per canonical job identity (uq_applications_user_identity).
- Status changes are compare-and-set: two runs can't both move the same row.
- Submission requires a claim (status 'submitting' + unique idempotency key);
  only the holder of that key can record the outcome.
- Creating/claiming takes a per-user advisory lock, so the fuzzy cross-check
  ("did I already apply to this under a slightly different title?") can't race.

Functions never commit; the caller owns the transaction. Commit right after
calling them so the lock is held briefly.
"""
from __future__ import annotations

import uuid
from dataclasses import dataclass
from datetime import datetime, timezone

from sqlalchemy import func, select, update
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.orm import Session

from app.models import Application, ApplicationEvent, Job
from app.models.enums import (Actor, ApplicationStatus as S, Platform,
                              SUBMITTED_STATUSES)
from app.services.dedup_service import find_fuzzy_match, signature_of
from app.services.job_service import JobPosting, ingest_job
from app.utils.normalize import canonicalize_url

_LOCK_NAMESPACE = 7310  # arbitrary constant: "application writes" lock family

ALLOWED_TRANSITIONS: dict[S, frozenset[S]] = {
    S.READY_TO_APPLY: frozenset({S.APPROVAL_REQUIRED, S.SUBMITTING, S.APPLIED, S.SKIPPED}),
    S.APPROVAL_REQUIRED: frozenset({S.READY_TO_APPLY, S.APPLIED, S.SKIPPED}),
    # Leaving 'submitting' normally goes through record_submission_result();
    # you may also resolve a stuck submission by hand.
    S.SUBMITTING: frozenset({S.APPLIED, S.FAILED}),
    S.FAILED: frozenset({S.READY_TO_APPLY, S.APPROVAL_REQUIRED, S.APPLIED, S.SKIPPED}),
    S.SKIPPED: frozenset({S.READY_TO_APPLY, S.APPROVAL_REQUIRED, S.APPLIED}),
    S.APPLIED: frozenset({S.INTERVIEW, S.REJECTED, S.WITHDRAWN}),
    S.INTERVIEW: frozenset({S.OFFER, S.REJECTED, S.WITHDRAWN}),
    S.OFFER: frozenset({S.WITHDRAWN}),
    S.REJECTED: frozenset(),
    S.WITHDRAWN: frozenset(),
}
# Statuses that block another application to a matching opening
BLOCKING_STATUSES = SUBMITTED_STATUSES | {S.SUBMITTING}


class ApplicationError(Exception):
    pass


class InvalidTransition(ApplicationError):
    pass


class ConcurrentUpdate(ApplicationError):
    """The row changed under us (another run/user got there first)."""


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _lock_user(db: Session, user_id: int) -> None:
    db.execute(select(func.pg_advisory_xact_lock(_LOCK_NAMESPACE, user_id)))


def _log(db: Session, app_id: int, from_s: str | None, to_s: str,
         actor: Actor, note: str | None) -> None:
    db.add(ApplicationEvent(application_id=app_id, from_status=from_s,
                            to_status=to_s, actor=actor.value, note=note))


def _get_owned(db: Session, user_id: int, application_id: int) -> Application:
    app = db.get(Application, application_id, populate_existing=True)
    if app is None or app.user_id != user_id:
        raise ApplicationError(f"Application {application_id} not found")
    return app


def _fuzzy_blocker(db: Session, user_id: int, identity, description: str | None,
                   statuses) -> tuple[Application, str] | None:
    """An application (in one of `statuses`) for a *different* identity that is
    the same opening as `identity` (catches splits the ingest step missed)."""
    match = find_fuzzy_match(db, user_id, signature_of(identity), description,
                             application_statuses=[st.value for st in statuses],
                             exclude_id=identity.id)
    if not match:
        return None
    other_identity, decision = match
    other = db.scalar(select(Application).where(
        Application.user_id == user_id,
        Application.job_identity_id == other_identity.id))
    return (other, decision.reason) if other else None

# ---------------------------------------------------------------- create


@dataclass(frozen=True)
class CreateResult:
    application: Application
    created: bool
    reason: str


def create_application(db: Session, user_id: int, job: Job, *,
                       status: S = S.READY_TO_APPLY,
                       note: str | None = None) -> CreateResult:
    """Queue a job for applying. Returns the existing application instead if
    this opening (or a fuzzy match of it) already has one."""
    if status not in (S.READY_TO_APPLY, S.APPROVAL_REQUIRED):
        raise ValueError("New applications start as ready_to_apply or approval_required")
    if job.user_id != user_id:
        raise ApplicationError("Job belongs to another user")

    _lock_user(db, user_id)
    existing = db.scalar(select(Application).where(
        Application.user_id == user_id,
        Application.job_identity_id == job.job_identity_id))
    if existing:
        return CreateResult(existing, False, "this opening already has an application")

    # Any existing application (even skipped) means this opening is handled
    blocker = _fuzzy_blocker(db, user_id, job.identity, job.description, S)
    if blocker:
        other, reason = blocker
        return CreateResult(other, False, f"matches application #{other.id}: {reason}")

    app_id = db.scalar(
        pg_insert(Application).values(
            user_id=user_id, job_identity_id=job.job_identity_id, job_id=job.id,
            status=status.value,
        ).on_conflict_do_nothing(constraint="uq_applications_user_identity")
        .returning(Application.id))
    if app_id is None:  # defensive: unique constraint caught a race
        existing = db.scalar(select(Application).where(
            Application.user_id == user_id,
            Application.job_identity_id == job.job_identity_id))
        return CreateResult(existing, False, "this opening already has an application")

    _log(db, app_id, None, status.value, Actor.SYSTEM, note)
    db.flush()
    return CreateResult(db.get(Application, app_id), True, "created")

# ---------------------------------------------------------------- transitions


def transition(db: Session, user_id: int, application_id: int, to_status: S, *,
               actor: Actor, note: str | None = None, **fields) -> Application:
    """Move an application to a new status (compare-and-set on the old status)."""
    actor = Actor(actor)
    app = _get_owned(db, user_id, application_id)
    from_status = S(app.status)
    if to_status not in ALLOWED_TRANSITIONS[from_status]:
        raise InvalidTransition(f"{from_status} -> {to_status} is not allowed")
    if from_status == S.SUBMITTING and actor != Actor.USER:
        raise InvalidTransition("System must use record_submission_result()")

    values = dict(fields, status=to_status.value)
    if to_status == S.APPLIED and app.applied_at is None and "applied_at" not in fields:
        values["applied_at"] = _now()

    result = db.execute(
        update(Application)
        .where(Application.id == app.id, Application.status == from_status.value)
        .values(**values).returning(Application.id))
    if result.scalar() is None:
        raise ConcurrentUpdate(f"Application {app.id} changed concurrently")
    _log(db, app.id, from_status.value, to_status.value, actor, note)
    db.flush()
    return _get_owned(db, user_id, app.id)

# ---------------------------------------------------------------- submission


def begin_submission(db: Session, user_id: int, application_id: int) -> str | None:
    """Claim a ready application for automated submission.

    Returns the idempotency key to pass to record_submission_result(), or None
    if it must not be submitted (not ready, or a matching opening was applied
    to in the meantime, in which case it is marked skipped).
    """
    _lock_user(db, user_id)
    app = _get_owned(db, user_id, application_id)
    if S(app.status) != S.READY_TO_APPLY:
        return None

    blocker = _fuzzy_blocker(db, user_id, app.identity,
                             app.job.description if app.job else None, BLOCKING_STATUSES)
    if blocker:
        other, reason = blocker
        transition(db, user_id, app.id, S.SKIPPED, actor=Actor.SYSTEM,
                   note=f"duplicate of application #{other.id}: {reason}")
        return None

    key = uuid.uuid4().hex
    claimed = db.scalar(
        update(Application)
        .where(Application.id == app.id, Application.status == S.READY_TO_APPLY.value)
        .values(status=S.SUBMITTING.value, idempotency_key=key,
                submission_started_at=_now(), failure_reason=None)
        .returning(Application.id))
    if claimed is None:
        return None
    _log(db, app.id, S.READY_TO_APPLY.value, S.SUBMITTING.value, Actor.SYSTEM, None)
    db.flush()
    return key


def record_submission_result(db: Session, user_id: int, application_id: int,
                             idempotency_key: str, *, confirmed: bool,
                             applied_via: Platform | None = None,
                             confirmation_ref: str | None = None,
                             error: str | None = None) -> Application:
    """Record the outcome of a claimed submission.

    confirmed=True only when the platform confirmed it. confirmed=False only
    when it definitely did NOT go through. If the outcome is unknown (timeout,
    crash), don't call this: the application stays 'submitting', which blocks
    any retry until you check it by hand.
    """
    if confirmed:
        values = dict(status=S.APPLIED.value, applied_at=_now(),
                      confirmation_ref=confirmation_ref,
                      applied_via=applied_via.value if applied_via else None)
    else:
        values = dict(status=S.FAILED.value, failure_reason=error or "unknown error")

    done = db.scalar(
        update(Application)
        .where(Application.id == application_id, Application.user_id == user_id,
               Application.status == S.SUBMITTING.value,
               Application.idempotency_key == idempotency_key)
        .values(**values).returning(Application.id))
    app = _get_owned(db, user_id, application_id)
    if done is None:
        # Same key already recorded -> idempotent repeat call; anything else is a bug.
        if app.idempotency_key == idempotency_key and app.status == values["status"]:
            return app
        raise ConcurrentUpdate(
            f"Application {application_id} is not awaiting this submission")
    _log(db, app.id, S.SUBMITTING.value, values["status"], Actor.SYSTEM, error)
    db.flush()
    return app

# ---------------------------------------------------------------- manual


def mark_applied_manually(db: Session, user_id: int, *, job_id: int | None = None,
                          company: str | None = None, title: str | None = None,
                          location: str | None = None, url: str | None = None,
                          platform: Platform = Platform.OTHER,
                          applied_at: datetime | None = None,
                          note: str | None = None) -> Application:
    """You applied yourself (LinkedIn, Naukri, anywhere): record it so the
    system never applies to this opening, or any posting of it, again.

    Pass either job_id (a job the system already found) or company + title.
    """
    _lock_user(db, user_id)
    if job_id is not None:
        job = db.get(Job, job_id)
        if job is None or job.user_id != user_id:
            raise ApplicationError(f"Job {job_id} not found")
    else:
        if not company or not title:
            raise ValueError("Give job_id, or company and title")
        canonical = canonicalize_url(url)
        manual_id = "manual:" + (canonical or f"{company}|{title}|{location or ''}").lower()
        job = ingest_job(db, user_id, JobPosting(
            source=platform, source_job_id=manual_id[:255], title=title,
            company_name=company, location=location, job_url=url or "")).job

    when = applied_at or _now()
    existing = db.scalar(select(Application).where(
        Application.user_id == user_id,
        Application.job_identity_id == job.job_identity_id))
    if existing is None:
        app_id = db.scalar(
            pg_insert(Application).values(
                user_id=user_id, job_identity_id=job.job_identity_id, job_id=job.id,
                status=S.APPLIED.value, is_manual=True, applied_via=platform.value,
                applied_at=when,
            ).on_conflict_do_nothing(constraint="uq_applications_user_identity")
            .returning(Application.id))
        if app_id is not None:
            _log(db, app_id, None, S.APPLIED.value, Actor.USER, note)
            db.flush()
            return db.get(Application, app_id)
        existing = db.scalar(select(Application).where(
            Application.user_id == user_id,
            Application.job_identity_id == job.job_identity_id))

    if S(existing.status) in SUBMITTED_STATUSES:
        return existing  # already recorded as applied: nothing to do
    return transition(db, user_id, existing.id, S.APPLIED, actor=Actor.USER, note=note,
                      is_manual=True, applied_via=platform.value, applied_at=when)
