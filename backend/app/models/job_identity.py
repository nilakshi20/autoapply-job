from sqlalchemy import Boolean, ForeignKey, Index, Integer, String, UniqueConstraint, text
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from app.database.base import Base, TimestampMixin


class JobIdentity(TimestampMixin, Base):
    """The canonical "this role at this company" that duplicate postings share.

    The same opening found on LinkedIn, Naukri and Indeed = several `jobs`
    rows pointing at ONE identity. Applications hang off the identity, and
    the database allows at most one application per identity.
    """
    __tablename__ = "job_identities"
    __table_args__ = (
        UniqueConstraint("user_id", "identity_hash", name="uq_job_identities_user_hash"),
        Index("ix_job_identities_user_company_core", "user_id", "company_core"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    user_id: Mapped[int] = mapped_column(
        ForeignKey("users.id", ondelete="CASCADE"), nullable=False)
    # sha256 of "company::title::location_key"
    identity_hash: Mapped[str] = mapped_column(String(64), nullable=False)
    normalized_company: Mapped[str] = mapped_column(String(255), nullable=False)
    company_core: Mapped[str] = mapped_column(String(255), nullable=False)
    normalized_title: Mapped[str] = mapped_column(String(255), nullable=False)
    location_key: Mapped[str] = mapped_column(String(255), nullable=False)
    cities: Mapped[list[str]] = mapped_column(
        JSONB, nullable=False, server_default=text("'[]'::jsonb"))
    is_remote: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default="false")
