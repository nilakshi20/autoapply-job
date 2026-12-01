from datetime import date, datetime
from typing import Any

from sqlalchemy import (CheckConstraint, Date, DateTime, ForeignKey, Index,
                        Integer, String, Text, func, text)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from app.database.base import Base
from app.models.enums import RunStatus, sql_in


class PipelineRun(Base):
    """One execution of the daily pipeline (logic arrives in Phase G)."""
    __tablename__ = "pipeline_runs"
    __table_args__ = (
        CheckConstraint(sql_in("status", RunStatus), name="status_valid"),
        # Database-enforced: at most one running pipeline per user
        Index("uq_pipeline_runs_one_running", "user_id", unique=True,
              postgresql_where=text("status = 'running'")),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    user_id: Mapped[int] = mapped_column(
        ForeignKey("users.id", ondelete="CASCADE"), index=True, nullable=False)
    trigger: Mapped[str] = mapped_column(String(20), nullable=False)  # schedule / manual
    run_date: Mapped[date] = mapped_column(Date, nullable=False)
    status: Mapped[str] = mapped_column(String(20), nullable=False)
    started_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False)
    heartbeat_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    stats: Mapped[dict[str, Any]] = mapped_column(
        JSONB, nullable=False, server_default=text("'{}'::jsonb"))
    error: Mapped[str | None] = mapped_column(Text)
