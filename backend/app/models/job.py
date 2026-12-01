from datetime import datetime
from decimal import Decimal
from typing import Any

from sqlalchemy import (CheckConstraint, DateTime, ForeignKey, Index, Integer,
                        Numeric, String, Text, UniqueConstraint, func, text)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.database.base import Base, TimestampMixin
from app.models.enums import IdentityMatch, JobStatus, Platform, sql_in
from app.models.job_identity import JobIdentity


class Job(TimestampMixin, Base):
    """One discovered posting on one platform (was LinkedIn-only before)."""
    __tablename__ = "jobs"
    __table_args__ = (
        UniqueConstraint("user_id", "source", "source_job_id",
                         name="uq_jobs_user_source_job"),
        Index("ix_jobs_user_canonical_url", "user_id", "canonical_url"),
        Index("ix_jobs_user_status", "user_id", "status"),
        CheckConstraint(sql_in("source", Platform), name="source_valid"),
        CheckConstraint(sql_in("status", JobStatus), name="status_valid"),
        CheckConstraint(sql_in("identity_match", IdentityMatch), name="identity_match_valid"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    user_id: Mapped[int] = mapped_column(
        ForeignKey("users.id", ondelete="CASCADE"), nullable=False)
    job_source_id: Mapped[int | None] = mapped_column(
        ForeignKey("job_sources.id", ondelete="SET NULL"))
    company_id: Mapped[int | None] = mapped_column(
        ForeignKey("companies.id", ondelete="SET NULL"))
    job_identity_id: Mapped[int] = mapped_column(
        ForeignKey("job_identities.id", ondelete="RESTRICT"), index=True, nullable=False)

    # Which platform and that platform's own ID (was linkedin_job_id)
    source: Mapped[str] = mapped_column(String(30), nullable=False)
    source_job_id: Mapped[str] = mapped_column(String(255), nullable=False)

    title: Mapped[str] = mapped_column(String(255), nullable=False)
    company_name: Mapped[str] = mapped_column(String(255), nullable=False)
    location: Mapped[str | None] = mapped_column(String(255))
    work_mode: Mapped[str | None] = mapped_column(String(20))
    job_url: Mapped[str] = mapped_column(String(1000), nullable=False)
    canonical_url: Mapped[str | None] = mapped_column(String(1000))
    apply_url: Mapped[str | None] = mapped_column(String(1000))
    description: Mapped[str | None] = mapped_column(Text)

    salary_min: Mapped[Decimal | None] = mapped_column(Numeric(14, 2))
    salary_max: Mapped[Decimal | None] = mapped_column(Numeric(14, 2))
    salary_currency: Mapped[str | None] = mapped_column(String(3))
    salary_text: Mapped[str | None] = mapped_column(String(255))
    experience_min_years: Mapped[Decimal | None] = mapped_column(Numeric(4, 1))
    experience_max_years: Mapped[Decimal | None] = mapped_column(Numeric(4, 1))

    posted_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    last_seen_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False)
    status: Mapped[str] = mapped_column(
        String(30), nullable=False, server_default=JobStatus.DISCOVERED.value)

    # Duplicate-detection explainability
    identity_match: Mapped[str] = mapped_column(String(10), nullable=False)
    identity_match_score: Mapped[Decimal | None] = mapped_column(Numeric(5, 2))
    duplicate_of_job_id: Mapped[int | None] = mapped_column(
        ForeignKey("jobs.id", ondelete="SET NULL"))

    raw: Mapped[dict[str, Any] | None] = mapped_column(JSONB)

    identity: Mapped[JobIdentity] = relationship()
