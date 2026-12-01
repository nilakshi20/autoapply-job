"""Cross-platform duplicate detection.

Two layers:
1. `same_role()` - pure decision: are two postings the same opening?
2. `resolve_identity()` - find or create the canonical JobIdentity for a posting,
   checking (in order) exact identity, canonical URL, then fuzzy match.
"""
from __future__ import annotations

from collections.abc import Callable, Iterable
from dataclasses import dataclass

from rapidfuzz import fuzz, process
from sqlalchemy import exists, or_, select
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.orm import Session

from app.models import Application, Job, JobIdentity
from app.models.enums import IdentityMatch
from app.utils import constants as C
from app.utils.normalize import (NormalizedLocation, RoleSignature,
                                 locations_compatible, seniority_markers)
from app.utils.text_similarity import description_similarity


@dataclass(frozen=True)
class MatchDecision:
    same: bool
    score: float          # title similarity 0-100
    reason: str


def companies_match(a: RoleSignature, b: RoleSignature) -> bool:
    if a.company == b.company or a.company_core == b.company_core:
        return True
    return fuzz.ratio(a.company, b.company) >= C.COMPANY_MATCH_MIN


def same_role(a: RoleSignature, b: RoleSignature,
              desc_similarity: Callable[[], float | None] | None = None) -> MatchDecision:
    """Decide whether two postings are the same opening.

    `desc_similarity` is called lazily, only for borderline titles.
    """
    if not companies_match(a, b):
        return MatchDecision(False, 0, "different company")
    if a.seniority != b.seniority:
        return MatchDecision(False, 0, "different seniority")
    if not locations_compatible(a.location, b.location):
        return MatchDecision(False, 0, "different location")

    score = fuzz.token_sort_ratio(a.title, b.title)
    if score >= C.TITLE_MATCH_STRONG:
        return MatchDecision(True, score, "same title")
    if score < C.TITLE_MATCH_WITH_IDENTICAL_DESC or desc_similarity is None:
        return MatchDecision(False, score, "different title")

    sim = desc_similarity()
    if sim is None:
        return MatchDecision(False, score, "different title, no description to compare")
    if score >= C.TITLE_MATCH_BORDERLINE and sim >= C.DESC_SIMILAR:
        return MatchDecision(True, score, f"similar title, similar description ({sim:.2f})")
    if sim >= C.DESC_NEAR_IDENTICAL:
        return MatchDecision(True, score, f"near-identical description ({sim:.2f})")
    return MatchDecision(False, score, f"different title (description {sim:.2f})")


def signature_of(identity: JobIdentity) -> RoleSignature:
    return RoleSignature(
        company=identity.normalized_company,
        company_core=identity.company_core,
        title=identity.normalized_title,
        location=NormalizedLocation(frozenset(identity.cities), identity.is_remote),
    )


def _latest_description(db: Session, identity_id: int) -> str | None:
    return db.scalar(
        select(Job.description)
        .where(Job.job_identity_id == identity_id, Job.description.is_not(None))
        .order_by(Job.id.desc()).limit(1)
    )


def find_fuzzy_match(db: Session, user_id: int, sig: RoleSignature,
                     description: str | None, *,
                     application_statuses: Iterable[str] | None = None,
                     exclude_id: int | None = None,
                     source_id: int | None = None) -> tuple[JobIdentity, MatchDecision] | None:
    """Best existing identity that `same_role` says is this opening, if any.

    With `application_statuses`, only identities whose application is in one
    of those statuses are considered.

    With `source_id` (the source the new posting came from), identities known
    only from that same source are skipped: two listings with different IDs
    on one company's own board are separate postings by definition (exact
    company/title/location matches are still merged earlier). This also keeps
    a 900-job board from being compared pairwise against itself.
    """
    cores_q = select(JobIdentity.company_core).where(JobIdentity.user_id == user_id)
    if application_statuses is not None:
        statuses = list(application_statuses)
        cores_q = cores_q.join(Application, Application.job_identity_id == JobIdentity.id).where(
            Application.status.in_(statuses))
    cores = list(db.scalars(cores_q.distinct()))
    if not cores:
        return None
    similar_cores = {sig.company_core} | {
        c for c, score, _ in process.extract(sig.company_core, cores, scorer=fuzz.ratio,
                                             limit=None, score_cutoff=C.COMPANY_MATCH_MIN)
    }

    cand_q = select(JobIdentity).where(JobIdentity.user_id == user_id,
                                       JobIdentity.company_core.in_(similar_cores))
    if application_statuses is not None:
        cand_q = cand_q.join(Application, Application.job_identity_id == JobIdentity.id).where(
            Application.status.in_(statuses))
    if exclude_id is not None:
        cand_q = cand_q.where(JobIdentity.id != exclude_id)
    if source_id is not None:
        seen_elsewhere = exists().where(
            Job.job_identity_id == JobIdentity.id,
            or_(Job.job_source_id.is_(None), Job.job_source_id != source_id))
        has_application = exists().where(Application.job_identity_id == JobIdentity.id)
        cand_q = cand_q.where(or_(seen_elsewhere, has_application))

    best: tuple[JobIdentity, MatchDecision] | None = None
    for cand in db.scalars(cand_q):
        cand_sig = signature_of(cand)
        if seniority_markers(cand_sig.title) != sig.seniority:
            continue
        decision = same_role(
            sig, cand_sig,
            desc_similarity=lambda c=cand: description_similarity(
                description, _latest_description(db, c.id)),
        )
        if decision.same and (best is None or decision.score > best[1].score):
            best = (cand, decision)
    return best


@dataclass(frozen=True)
class IdentityResolution:
    identity: JobIdentity
    match: IdentityMatch
    score: float | None
    reason: str


def resolve_identity(db: Session, user_id: int, sig: RoleSignature, *,
                     canonical_url: str | None = None,
                     description: str | None = None,
                     source_id: int | None = None) -> IdentityResolution:
    """Find the canonical identity for a posting, creating one if it's new."""
    exact = db.scalar(select(JobIdentity).where(
        JobIdentity.user_id == user_id, JobIdentity.identity_hash == sig.identity_hash))
    if exact:
        return IdentityResolution(exact, IdentityMatch.EXACT, 100, "same company/title/location")

    if canonical_url:
        by_url = db.scalar(
            select(JobIdentity).join(Job, Job.job_identity_id == JobIdentity.id)
            .where(Job.user_id == user_id, Job.canonical_url == canonical_url).limit(1))
        if by_url:
            return IdentityResolution(by_url, IdentityMatch.URL, 100, "same job URL")

    fuzzy = find_fuzzy_match(db, user_id, sig, description, source_id=source_id)
    if fuzzy:
        identity, decision = fuzzy
        return IdentityResolution(identity, IdentityMatch.FUZZY, decision.score, decision.reason)

    # New identity. ON CONFLICT makes concurrent inserts of the same key safe.
    db.execute(
        pg_insert(JobIdentity).values(
            user_id=user_id, identity_hash=sig.identity_hash,
            normalized_company=sig.company, company_core=sig.company_core,
            normalized_title=sig.title, location_key=sig.location.key,
            cities=sorted(sig.location.cities), is_remote=sig.location.remote,
        ).on_conflict_do_nothing(constraint="uq_job_identities_user_hash")
    )
    identity = db.scalar(select(JobIdentity).where(
        JobIdentity.user_id == user_id, JobIdentity.identity_hash == sig.identity_hash))
    return IdentityResolution(identity, IdentityMatch.NEW, None, "new opening")
