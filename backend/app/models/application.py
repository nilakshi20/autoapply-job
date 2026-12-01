from datetime import datetime

from sqlalchemy import (Boolean, CheckConstraint, DateTime, ForeignKey, Integer,
                        String, Text, UniqueConstraint, func)
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.database.base import Base, TimestampMixin
from app.models.enums import (Actor, ApplicationStatus, Platform,
                              SUBMITTED_STATUSES, sql_in)
from app.models.job import Job
from app.models.job_identity import JobIdentity

_submitted = ", ".join(f"'{s.value}'" for s in SUBMITTED_STATUSES)


class Application(TimestampMixin, Base):
    """Your application (or decision) for one canonical job identity.

    uq_applications_user_identity is the hard guarantee against applying
    twice: a second row for the same identity cannot exist.
    """
    __tablename__ = "applications"
    __table_args__ = (
        UniqueConstraint("user_id", "job_identity_id", name="uq_applications_user_identity"),
        CheckConstraint(sql_in("status", ApplicationStatus), name="status_valid"),
        CheckConstraint(
            f"status NOT IN ({_submitted}) OR applied_at IS NOT NULL",
            name="applied_at_when_submitted",
        ),
        CheckConstraint(
            "status <> 'submitting' OR idempotency_key IS NOT NULL",
            name="key_when_submitting",
        ),
        CheckConstraint(
            f"applied_via IS NULL OR {sql_in('applied_via', Platform)}",
            name="applied_via_valid",
        ),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    user_id: Mapped[int] = mapped_column(
        ForeignKey("users.id", ondelete="CASCADE"), index=True, nullable=False)
    job_identity_id: Mapped[int] = mapped_column(
        ForeignKey("job_identities.id", ondelete="RESTRICT"), nullable=False)
    # The specific posting used to apply (if any)
    job_id: Mapped[int | None] = mapped_column(ForeignKey("jobs.id", ondelete="SET NULL"))

    status: Mapped[str] = mapped_column(String(30), nullable=False)
    is_manual: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default="false")
    applied_via: Mapped[str | None] = mapped_column(String(30))
    applied_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))

    # Set when a run claims the application for submission; unique so the
    # same submission attempt can never be recorded twice.
    idempotency_key: Mapped[str | None] = mapped_column(String(64), unique=True)
    submission_started_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    confirmation_ref: Mapped[str | None] = mapped_column(String(255))
    failure_reason: Mapped[str | None] = mapped_column(Text)
    notes: Mapped[str | None] = mapped_column(Text)

    identity: Mapped[JobIdentity] = relationship()
    job: Mapped[Job | None] = relationship()
    events: Mapped[list["ApplicationEvent"]] = relationship(
        back_populates="application", cascade="all, delete-orphan",
        order_by="ApplicationEvent.id")


class ApplicationEvent(Base):
    """Audit trail: every status change, by whom."""
    __tablename__ = "application_events"
    __table_args__ = (
        CheckConstraint(sql_in("actor", Actor), name="actor_valid"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    application_id: Mapped[int] = mapped_column(
        ForeignKey("applications.id", ondelete="CASCADE"), index=True, nullable=False)
    from_status: Mapped[str | None] = mapped_column(String(30))
    to_status: Mapped[str] = mapped_column(String(30), nullable=False)
    actor: Mapped[str] = mapped_column(String(10), nullable=False)
    note: Mapped[str | None] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False)

    application: Mapped[Application] = relationship(back_populates="events")
