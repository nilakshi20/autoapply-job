"""Matching, labels and the trainable relevance model."""
from datetime import datetime

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, ConfigDict
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.api.deps import get_current_user
from app.database.session import get_db
from app.ml.classifier import NotEnoughLabels
from app.ml.embeddings import EmbeddingUnavailable
from app.models import Job, JobMatch, MLModel, User
from app.services import matching_service as ms

router = APIRouter(tags=["matching"])


class RunIn(BaseModel):
    force: bool = False


class MatchOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    job_id: int
    score: float
    category: str
    components: dict
    matched_skills: list[str]
    missing_skills: list[str]
    experience_fit: str
    location_fit: str
    reasons: list[str]
    scorer_version: str
    model_version: int | None
    computed_at: datetime


class LabelIn(BaseModel):
    relevant: bool


class TrainIn(BaseModel):
    activate: bool | None = None   # None = only if it beats the rules


class ModelOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    version: int
    algorithm: str
    metrics: dict
    n_samples: int
    n_relevant: int
    is_active: bool
    trained_at: datetime


class ActiveIn(BaseModel):
    version: int | None


@router.post("/matching/run")
def run_matching(body: RunIn, user: User = Depends(get_current_user),
                 db: Session = Depends(get_db)):
    try:
        s = ms.match_jobs(db, user.id, force=body.force)
    except ms.MatchingError as e:
        raise HTTPException(422, str(e))
    except EmbeddingUnavailable as e:
        raise HTTPException(503, str(e))
    return {"scored": s.scored, "unchanged": s.unchanged, "by_category": s.by_category,
            "model_version": s.model_version, "embedding_model": s.embedding_model}


@router.get("/jobs/{job_id}/match", response_model=MatchOut)
def get_match(job_id: int, user: User = Depends(get_current_user),
              db: Session = Depends(get_db)):
    m = db.scalar(select(JobMatch).where(JobMatch.user_id == user.id, JobMatch.job_id == job_id))
    if m is None:
        raise HTTPException(404, "No match score for this job yet")
    return m


@router.put("/jobs/{job_id}/label")
def label(job_id: int, body: LabelIn, user: User = Depends(get_current_user),
          db: Session = Depends(get_db)):
    try:
        ms.label_job(db, user.id, job_id, body.relevant)
    except ms.MatchingError as e:
        raise HTTPException(404, str(e))
    db.commit()
    return {"job_id": job_id, "relevant": body.relevant, **ms.label_counts(db, user.id)}


@router.get("/ml/labels")
def labels(user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    return ms.label_counts(db, user.id)


@router.post("/ml/train")
def train(body: TrainIn, user: User = Depends(get_current_user),
          db: Session = Depends(get_db)):
    try:
        out = ms.train_model(db, user.id, activate=body.activate)
    except NotEnoughLabels as e:
        raise HTTPException(422, str(e))
    return {"version": out.model.version, "activated": out.activated, "message": out.message,
            "metrics": out.model.metrics}


@router.get("/ml/models", response_model=list[ModelOut])
def models(user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    return list(db.scalars(select(MLModel).where(MLModel.user_id == user.id)
                           .order_by(MLModel.version.desc())))


@router.put("/ml/models/active")
def set_active(body: ActiveIn, user: User = Depends(get_current_user),
               db: Session = Depends(get_db)):
    try:
        ms.set_active_model(db, user.id, body.version)
    except ms.MatchingError as e:
        raise HTTPException(404, str(e))
    return {"active_version": body.version}
