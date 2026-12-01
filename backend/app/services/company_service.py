"""Target companies and their job sources (everything scoped to one user)."""
from __future__ import annotations

from typing import Any

from pydantic import BaseModel, Field, ValidationError
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session, selectinload

from app.integrations.detect import IDENTIFIER_RE
from app.models import Company, JobSource
from app.models.enums import ATS_PLATFORMS, DISCOVERY_PLATFORMS, Platform
from app.utils.normalize import normalize_company


class NotFound(Exception):
    pass


class Conflict(Exception):
    pass


class AdzunaConfig(BaseModel):
    """Leave `what`/`where` empty to search your profile's roles x locations."""
    country: str = Field("in", pattern=r"^[a-z]{2}$")
    what: str | None = Field(None, max_length=200)
    where: str | None = Field(None, max_length=200)
    max_days_old: int = Field(3, ge=1, le=30)
    results_per_page: int = Field(50, ge=1, le=50)
    max_pages: int = Field(1, ge=1, le=5)


class LeverConfig(BaseModel):
    region: str = Field("global", pattern=r"^(global|eu)$")


def _validate_config(platform: Platform, config: dict[str, Any] | None) -> dict[str, Any]:
    try:
        if platform == Platform.ADZUNA:
            return AdzunaConfig(**(config or {})).model_dump(exclude_none=True)
        if platform == Platform.LEVER:
            return LeverConfig(**(config or {})).model_dump()
    except ValidationError as e:
        raise ValueError(f"Invalid {platform} config: {e.errors()[0]['msg']}")
    if config:
        raise ValueError(f"{platform} sources take no config")
    return {}

# ---------------------------------------------------------------- companies


def list_companies(db: Session, user_id: int) -> list[Company]:
    return list(db.scalars(select(Company).where(Company.user_id == user_id)
                           .options(selectinload(Company.sources)).order_by(Company.name)))


def get_company(db: Session, user_id: int, company_id: int) -> Company:
    c = db.get(Company, company_id)
    if c is None or c.user_id != user_id:
        raise NotFound("Company not found")
    return c


def create_company(db: Session, user_id: int, *, name: str, careers_url: str | None = None,
                   website: str | None = None, notes: str | None = None,
                   enabled: bool = True) -> Company:
    name = name.strip()
    normalized = normalize_company(name) or name.lower()
    company = Company(user_id=user_id, name=name, normalized_name=normalized,
                      careers_url=careers_url, website=website, notes=notes, enabled=enabled)
    db.add(company)
    try:
        db.flush()
    except IntegrityError:
        db.rollback()
        raise Conflict(f"You already have a company named like {name!r}")
    return company


def update_company(db: Session, user_id: int, company_id: int, **fields) -> Company:
    c = get_company(db, user_id, company_id)
    for key in ("careers_url", "website", "notes", "enabled"):
        if key in fields:
            setattr(c, key, fields[key])
    if fields.get("name"):
        c.name = fields["name"].strip()
        c.normalized_name = normalize_company(c.name) or c.name.lower()
    try:
        db.flush()
    except IntegrityError:
        db.rollback()
        raise Conflict("You already have a company with that name")
    return c


def delete_company(db: Session, user_id: int, company_id: int) -> None:
    """Deletes the company and its sources. Discovered jobs and applications stay."""
    db.delete(get_company(db, user_id, company_id))
    db.flush()

# ---------------------------------------------------------------- sources


def list_sources(db: Session, user_id: int) -> list[JobSource]:
    return list(db.scalars(select(JobSource).where(JobSource.user_id == user_id)
                           .order_by(JobSource.id)))


def get_source(db: Session, user_id: int, source_id: int) -> JobSource:
    s = db.get(JobSource, source_id)
    if s is None or s.user_id != user_id:
        raise NotFound("Source not found")
    return s


def add_source(db: Session, user_id: int, *, platform: str, identifier: str,
               company_id: int | None = None, config: dict | None = None,
               enabled: bool = True) -> JobSource:
    try:
        platform = Platform(platform)
    except ValueError:
        raise ValueError(f"Unknown platform {platform!r}")
    if platform not in DISCOVERY_PLATFORMS:
        raise ValueError(f"{platform} has no authorized job API; record applications "
                         "made there manually instead")
    identifier = identifier.strip()
    if not IDENTIFIER_RE.match(identifier):
        raise ValueError("Identifier may only contain letters, digits, '.', '_' and '-'")
    if platform in ATS_PLATFORMS:
        if company_id is None:
            raise ValueError(f"{platform} sources must belong to a company")
        get_company(db, user_id, company_id)
    elif company_id is not None:
        raise ValueError("Adzuna sources are searches, not tied to one company")

    source = JobSource(user_id=user_id, company_id=company_id, platform=platform.value,
                       identifier=identifier, config=_validate_config(platform, config),
                       enabled=enabled)
    db.add(source)
    try:
        db.flush()
    except IntegrityError:
        db.rollback()
        raise Conflict(f"{platform} source {identifier!r} already exists")
    return source


def update_source(db: Session, user_id: int, source_id: int, **fields) -> JobSource:
    s = get_source(db, user_id, source_id)
    if "enabled" in fields:
        s.enabled = fields["enabled"]
    if "config" in fields:
        s.config = _validate_config(Platform(s.platform), fields["config"])
    if fields.get("identifier") and fields["identifier"] != s.identifier:
        if not IDENTIFIER_RE.match(fields["identifier"]):
            raise ValueError("Invalid identifier")
        s.identifier = fields["identifier"]
        s.last_error, s.consecutive_failures = None, 0
    try:
        db.flush()
    except IntegrityError:
        db.rollback()
        raise Conflict("A source with that identifier already exists")
    return s


def delete_source(db: Session, user_id: int, source_id: int) -> None:
    db.delete(get_source(db, user_id, source_id))
    db.flush()
