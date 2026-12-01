from decimal import Decimal

from sqlalchemy import CheckConstraint, ForeignKey, Integer, Numeric, text
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from app.database.base import Base, TimestampMixin


class Profile(TimestampMixin, Base):
    """Job-search preferences. One per user; edited from the dashboard."""
    __tablename__ = "profiles"
    __table_args__ = (
        CheckConstraint("daily_target BETWEEN 1 AND 200", name="daily_target_range"),
        CheckConstraint(
            "min_experience_years IS NULL OR max_experience_years IS NULL "
            "OR min_experience_years <= max_experience_years",
            name="experience_range",
        ),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    user_id: Mapped[int] = mapped_column(
        ForeignKey("users.id", ondelete="CASCADE"), unique=True, nullable=False
    )

    target_roles: Mapped[list[str]] = mapped_column(
        JSONB, nullable=False, server_default=text("'[]'::jsonb"))
    skills: Mapped[list[str]] = mapped_column(
        JSONB, nullable=False, server_default=text("'[]'::jsonb"))
    preferred_locations: Mapped[list[str]] = mapped_column(
        JSONB, nullable=False, server_default=text("'[]'::jsonb"))
    # any of: "remote", "office", "hybrid"
    work_modes: Mapped[list[str]] = mapped_column(
        JSONB, nullable=False, server_default=text("'[]'::jsonb"))

    min_experience_years: Mapped[Decimal | None] = mapped_column(Numeric(4, 1))
    max_experience_years: Mapped[Decimal | None] = mapped_column(Numeric(4, 1))
    min_ctc_lpa: Mapped[Decimal | None] = mapped_column(Numeric(6, 2))
    daily_target: Mapped[int] = mapped_column(Integer, nullable=False, server_default="50")
