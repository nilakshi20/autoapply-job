"""Score discovered jobs against your profile + resume; labels; model training."""
from __future__ import annotations

import hashlib
import io
import json
import logging
from dataclasses import dataclass, field

import joblib
import numpy as np
from sqlalchemy import func, select, update
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.orm import Session

from app.core.storage import LocalStorage, get_storage
from app.ml import classifier
from app.ml.embeddings import Embedder, default_embedder, from_bytes, to_bytes
from app.ml.scorer import (SCORER_VERSION, Candidate, JobFacts, MatchResult,
                           blend_with_model, location_component, score_job)
from app.ml.skills import canonicalize, extract_skills
from app.models import Job, JobEmbedding, JobLabel, JobMatch, MLModel, Profile
from app.models.enums import JobStatus, MatchCategory
from app.services.resume_service import default_resume

log = logging.getLogger(__name__)

RESUME_CHARS = 3000
JOB_DESCRIPTION_CHARS = 2000
BATCH = 200
_RESCORABLE = [JobStatus.DISCOVERED.value, JobStatus.MATCHED.value, JobStatus.NOT_RELEVANT.value]


class MatchingError(ValueError):
    pass

# ---------------------------------------------------------------- candidate


def build_candidate(db: Session, user_id: int, embedder: Embedder) -> Candidate:
    profile = db.scalar(select(Profile).where(Profile.user_id == user_id))
    if profile is None or not profile.target_roles:
        raise MatchingError("Add at least one target role to your profile first")
    resume = default_resume(db, user_id)
    skills = canonicalize(profile.skills) | set(resume.parsed_skills if resume else [])

    profile_text = (f"Target roles: {', '.join(profile.target_roles)}. "
                    f"Skills: {', '.join(sorted(skills))}. "
                    + ((resume.parsed_text or "")[:RESUME_CHARS] if resume else ""))
    vectors = embedder.embed(list(profile.target_roles) + [profile_text])

    fingerprint = json.dumps({
        "roles": profile.target_roles, "skills": sorted(skills),
        "locations": profile.preferred_locations, "modes": sorted(profile.work_modes),
        "exp": [str(profile.min_experience_years), str(profile.max_experience_years)],
        "ctc": str(profile.min_ctc_lpa), "resume": resume.sha256 if resume else None,
        "scorer": SCORER_VERSION, "embedder": embedder.name,
    }, sort_keys=True)
    return Candidate(
        target_roles=list(profile.target_roles), skills=skills,
        preferred_locations=list(profile.preferred_locations),
        work_modes={m.lower() for m in profile.work_modes},
        min_years=profile.min_experience_years, max_years=profile.max_experience_years,
        min_ctc_lpa=profile.min_ctc_lpa,
        role_vectors=vectors[:-1], profile_vector=vectors[-1],
        resume_id=resume.id if resume else None,
        profile_hash=hashlib.sha256(fingerprint.encode()).hexdigest(),
    )

# ---------------------------------------------------------------- embeddings


def _job_text(job: Job) -> str:
    return f"{job.title}. {(job.description or '')[:JOB_DESCRIPTION_CHARS]}"


def _text_hash(job: Job) -> str:
    return hashlib.sha256(f"{job.title}\x00{_job_text(job)}".encode()).hexdigest()


def ensure_embeddings(db: Session, jobs: list[Job],
                      embedder: Embedder) -> dict[int, tuple[np.ndarray, np.ndarray]]:
    """(title_vector, text_vector) per job; only new/changed jobs are embedded."""
    cached = {e.job_id: e for e in db.scalars(select(JobEmbedding).where(
        JobEmbedding.job_id.in_([j.id for j in jobs]), JobEmbedding.model == embedder.name))}
    out, todo = {}, []
    for job in jobs:
        e = cached.get(job.id)
        if e and e.text_hash == _text_hash(job):
            out[job.id] = (from_bytes(e.title_vector), from_bytes(e.text_vector))
        else:
            todo.append(job)
    if todo:
        vecs = embedder.embed([j.title for j in todo] + [_job_text(j) for j in todo])
        titles, texts = vecs[:len(todo)], vecs[len(todo):]
        rows = []
        for job, tv, xv in zip(todo, titles, texts):
            rows.append(dict(job_id=job.id, model=embedder.name, text_hash=_text_hash(job),
                             title_vector=to_bytes(tv), text_vector=to_bytes(xv)))
            out[job.id] = (tv, xv)
        stmt = pg_insert(JobEmbedding).values(rows)
        db.execute(stmt.on_conflict_do_update(index_elements=["job_id"], set_={
            c: stmt.excluded[c] for c in ("model", "text_hash", "title_vector", "text_vector")}))
    return out

# ---------------------------------------------------------------- model


def load_active_model(db: Session, user_id: int,
                      storage: LocalStorage | None = None) -> tuple[MLModel, object] | None:
    row = db.scalar(select(MLModel).where(MLModel.user_id == user_id, MLModel.is_active.is_(True)))
    if row is None:
        return None
    try:
        # Only ever loads files this app wrote to its own private storage.
        return row, joblib.load(io.BytesIO((storage or get_storage()).get(row.storage_key)))
    except FileNotFoundError:
        log.warning("Active model v%s file missing; using rules only", row.version)
        return None

# ---------------------------------------------------------------- matching


@dataclass
class MatchSummary:
    scored: int = 0
    unchanged: int = 0
    by_category: dict[str, int] = field(default_factory=lambda: {c.value: 0 for c in MatchCategory})
    model_version: int | None = None
    embedding_model: str = ""


def _facts(job: Job, vectors: tuple[np.ndarray, np.ndarray] | None,
           with_skills: bool = True) -> JobFacts:
    return JobFacts(
        title=job.title, location=job.location, work_mode=job.work_mode,
        experience_min=job.experience_min_years, experience_max=job.experience_max_years,
        salary_min=job.salary_min, salary_max=job.salary_max,
        salary_currency=job.salary_currency,
        skills=(extract_skills(f"{job.title}\n{job.description or ''}")
                if with_skills else set()),
        title_vector=vectors[0] if vectors else None,
        text_vector=vectors[1] if vectors else None,
    )


def _features(r: MatchResult) -> list[float]:
    return classifier.features_from_match(r.components, r.details,
                                          len(r.matched_skills), len(r.missing_skills))


def match_jobs(db: Session, user_id: int, *, embedder: Embedder | None = None,
               job_ids: list[int] | None = None, force: bool = False,
               embed_all: bool = False,
               storage: LocalStorage | None = None) -> MatchSummary:
    """Score open jobs. Skips jobs whose score is already up to date unless force.

    Jobs ruled out by location skip the (slow) embedding step unless embed_all
    (training needs full features)."""
    embedder = embedder or default_embedder()
    cand = build_candidate(db, user_id, embedder)
    active = load_active_model(db, user_id, storage)
    model_version = active[0].version if active else None
    summary = MatchSummary(model_version=model_version, embedding_model=embedder.name)

    q = select(Job).where(Job.user_id == user_id, Job.status.in_(_RESCORABLE)).order_by(Job.id)
    if job_ids is not None:
        q = q.where(Job.id.in_(job_ids))
    existing = {m.job_id: m for m in db.scalars(
        select(JobMatch).where(JobMatch.user_id == user_id))}

    def stale(job: Job) -> bool:
        m = existing.get(job.id)
        return force or m is None or m.profile_hash != cand.profile_hash \
            or m.model_version != model_version or m.computed_at < job.updated_at

    jobs = list(db.scalars(q))
    todo = [j for j in jobs if stale(j)]
    summary.unchanged = len(jobs) - len(todo)

    for start in range(0, len(todo), BATCH):
        batch = todo[start:start + BATCH]
        needs_vectors = [j for j in batch if embed_all
                         or location_component(cand, _facts(j, None, False))[0] > 0]
        vectors = ensure_embeddings(db, needs_vectors, embedder) if needs_vectors else {}
        rows = []
        for job in batch:
            result = score_job(cand, _facts(job, vectors.get(job.id)))
            prob = None
            if active:
                prob = float(active[1].predict_proba(np.array([_features(result)]))[0, 1])
                result = blend_with_model(result, prob)
            rows.append(_match_row(user_id, job, cand, result, embedder.name,
                                   model_version, prob))
            summary.scored += 1
            summary.by_category[result.category.value] += 1
        stmt = pg_insert(JobMatch).values(rows)
        db.execute(stmt.on_conflict_do_update(
            constraint="uq_job_matches_user_job",
            set_={k: stmt.excluded[k] for k in rows[0] if k not in ("user_id", "job_id")}))
        db.commit()
    return summary


def _match_row(user_id, job, cand, r: MatchResult, embedding_model, model_version,
               prob) -> dict:
    job.status = (JobStatus.NOT_RELEVANT if r.category == MatchCategory.NOT_RELEVANT
                  else JobStatus.MATCHED).value
    return dict(
        user_id=user_id, job_id=job.id, resume_id=cand.resume_id, score=r.score,
        category=r.category.value,
        components={"scores": r.components, "details": r.details, "rule_score": r.rule_score,
                    "gated": r.gated},
        matched_skills=r.matched_skills, missing_skills=r.missing_skills,
        experience_fit=r.experience_fit, location_fit=r.location_fit, reasons=r.reasons,
        profile_hash=cand.profile_hash, scorer_version=SCORER_VERSION,
        embedding_model=embedding_model, model_version=model_version,
        model_probability=prob, computed_at=func.now(),
    )

# ---------------------------------------------------------------- labels & training


def label_job(db: Session, user_id: int, job_id: int, relevant: bool) -> JobLabel:
    job = db.get(Job, job_id)
    if job is None or job.user_id != user_id:
        raise MatchingError("Job not found")
    db.execute(pg_insert(JobLabel).values(user_id=user_id, job_id=job_id, relevant=relevant)
               .on_conflict_do_update(constraint="uq_job_labels_user_job",
                                      set_={"relevant": relevant, "created_at": func.now()}))
    db.flush()
    return db.scalar(select(JobLabel).where(JobLabel.user_id == user_id,
                                            JobLabel.job_id == job_id))


def label_counts(db: Session, user_id: int) -> dict[str, int]:
    rows = dict(db.execute(select(JobLabel.relevant, func.count()).where(
        JobLabel.user_id == user_id).group_by(JobLabel.relevant)).all())
    return {"relevant": rows.get(True, 0), "not_relevant": rows.get(False, 0)}


@dataclass
class TrainOutcome:
    model: MLModel
    activated: bool
    message: str


def train_model(db: Session, user_id: int, *, embedder: Embedder | None = None,
                activate: bool | None = None,
                storage: LocalStorage | None = None) -> TrainOutcome:
    """Train on your labels and evaluate. By default the new model is only
    switched on if it beats the rule-based score in cross-validation."""
    storage = storage or get_storage()
    labels = list(db.scalars(select(JobLabel).where(JobLabel.user_id == user_id)))
    if not labels:
        raise classifier.NotEnoughLabels("No labelled jobs yet")

    # Features must come from the rule-based scores (what the model will see later)
    match_jobs(db, user_id, embedder=embedder, job_ids=[lb.job_id for lb in labels],
               embed_all=True, force=True, storage=storage)
    matches = {m.job_id: m for m in db.scalars(select(JobMatch).where(
        JobMatch.user_id == user_id, JobMatch.job_id.in_([lb.job_id for lb in labels])))}
    rows = [(lb, matches[lb.job_id]) for lb in labels if lb.job_id in matches]
    X = np.array([classifier.features_from_match(
        m.components["scores"], m.components["details"],
        len(m.matched_skills), len(m.missing_skills)) for _, m in rows])
    y = np.array([int(lb.relevant) for lb, _ in rows])
    rule_scores = np.array([m.components["rule_score"] for _, m in rows])

    report = classifier.train(X, y, rule_scores)   # raises NotEnoughLabels

    version = (db.scalar(select(func.max(MLModel.version)).where(
        MLModel.user_id == user_id)) or 0) + 1
    key = f"models/{user_id}/relevance_v{version}.joblib"
    buf = io.BytesIO()
    joblib.dump(report.model, buf)
    storage.put(key, buf.getvalue())

    should_activate = report.beats_rules if activate is None else activate
    if should_activate:
        db.execute(update(MLModel).where(MLModel.user_id == user_id).values(is_active=False))
    row = MLModel(user_id=user_id, version=version, algorithm=classifier.ALGORITHM,
                  feature_names=classifier.FEATURES, metrics=report.metrics,
                  n_samples=report.n_samples, n_relevant=report.n_relevant,
                  storage_key=key, is_active=should_activate)
    db.add(row)
    db.commit()

    cv, base = report.metrics["cross_validation"], report.metrics["rules_baseline"]
    verdict = "beats" if report.beats_rules else "does not beat"
    message = (f"Model v{version}: cross-validated F1 {cv['f1']} vs rules {base['f1']} "
               f"({verdict} the rules). "
               + ("Activated: scores will use it from the next matching run."
                  if should_activate else "Not activated; rules-only scoring stays."))
    return TrainOutcome(row, should_activate, message)


def set_active_model(db: Session, user_id: int, version: int | None) -> None:
    """Switch to a given model version, or None for rules only."""
    db.execute(update(MLModel).where(MLModel.user_id == user_id).values(is_active=False))
    if version is not None:
        row = db.scalar(select(MLModel).where(MLModel.user_id == user_id,
                                              MLModel.version == version))
        if row is None:
            raise MatchingError(f"No model version {version}")
        db.flush()
        row.is_active = True
    db.commit()
