from datetime import datetime
from decimal import Decimal
from typing import Any

from sqlalchemy import (Boolean, CheckConstraint, DateTime, Float, ForeignKey, Index,
                        Integer, LargeBinary, Numeric, String, UniqueConstraint, func, text)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from app.database.base import Base
from app.models.enums import MatchCategory, sql_in


class JobEmbedding(Base):
    """Cached embedding vectors for a job (recomputed only if its text changes)."""
    __tablename__ = "job_embeddings"

    job_id: Mapped[int] = mapped_column(
        ForeignKey("jobs.id", ondelete="CASCADE"), primary_key=True)
    model: Mapped[str] = mapped_column(String(200), nullable=False)
    text_hash: Mapped[str] = mapped_column(String(64), nullable=False)
    title_vector: Mapped[bytes] = mapped_column(LargeBinary, nullable=False)  # float32
    text_vector: Mapped[bytes] = mapped_column(LargeBinary, nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False)


class JobMatch(Base):
    """How well one job fits you, with the reasons."""
    __tablename__ = "job_matches"
    __table_args__ = (
        UniqueConstraint("user_id", "job_id", name="uq_job_matches_user_job"),
        CheckConstraint(sql_in("category", MatchCategory), name="category_valid"),
        CheckConstraint("score BETWEEN 0 AND 100", name="score_range"),
        Index("ix_job_matches_user_score", "user_id", "score"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    user_id: Mapped[int] = mapped_column(
        ForeignKey("users.id", ondelete="CASCADE"), nullable=False)
    job_id: Mapped[int] = mapped_column(
        ForeignKey("jobs.id", ondelete="CASCADE"), nullable=False)
    resume_id: Mapped[int | None] = mapped_column(
        ForeignKey("resumes.id", ondelete="SET NULL"))

    score: Mapped[Decimal] = mapped_column(Numeric(5, 2), nullable=False)
    category: Mapped[str] = mapped_column(String(20), nullable=False)
    # Each component's 0-1 score plus details; see app/ml/scorer.py
    components: Mapped[dict[str, Any]] = mapped_column(JSONB, nullable=False)
    matched_skills: Mapped[list[str]] = mapped_column(
        JSONB, nullable=False, server_default=text("'[]'::jsonb"))
    missing_skills: Mapped[list[str]] = mapped_column(
        JSONB, nullable=False, server_default=text("'[]'::jsonb"))
    experience_fit: Mapped[str] = mapped_column(String(30), nullable=False)
    location_fit: Mapped[str] = mapped_column(String(30), nullable=False)
    reasons: Mapped[list[str]] = mapped_column(
        JSONB, nullable=False, server_default=text("'[]'::jsonb"))

    # What produced this score, so stale scores are recomputed
    profile_hash: Mapped[str] = mapped_column(String(64), nullable=False)
    scorer_version: Mapped[str] = mapped_column(String(30), nullable=False)
    embedding_model: Mapped[str] = mapped_column(String(200), nullable=False)
    model_version: Mapped[int | None] = mapped_column(Integer)
    model_probability: Mapped[float | None] = mapped_column(Float)
    computed_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False)


class JobLabel(Base):
    """Your judgement of a job (training data for the classifier)."""
    __tablename__ = "job_labels"
    __table_args__ = (
        UniqueConstraint("user_id", "job_id", name="uq_job_labels_user_job"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    user_id: Mapped[int] = mapped_column(
        ForeignKey("users.id", ondelete="CASCADE"), nullable=False)
    job_id: Mapped[int] = mapped_column(
        ForeignKey("jobs.id", ondelete="CASCADE"), nullable=False)
    relevant: Mapped[bool] = mapped_column(Boolean, nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False)


class MLModel(Base):
    """A trained relevance classifier and its evaluation results."""
    __tablename__ = "ml_models"
    __table_args__ = (
        UniqueConstraint("user_id", "version", name="uq_ml_models_user_version"),
        Index("uq_ml_models_one_active", "user_id", unique=True,
              postgresql_where=text("is_active")),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    user_id: Mapped[int] = mapped_column(
        ForeignKey("users.id", ondelete="CASCADE"), nullable=False)
    version: Mapped[int] = mapped_column(Integer, nullable=False)
    algorithm: Mapped[str] = mapped_column(String(50), nullable=False)
    feature_names: Mapped[list[str]] = mapped_column(JSONB, nullable=False)
    metrics: Mapped[dict[str, Any]] = mapped_column(JSONB, nullable=False)
    n_samples: Mapped[int] = mapped_column(Integer, nullable=False)
    n_relevant: Mapped[int] = mapped_column(Integer, nullable=False)
    storage_key: Mapped[str] = mapped_column(String(500), nullable=False)
    is_active: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default="false")
    trained_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False)
