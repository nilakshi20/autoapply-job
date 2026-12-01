"""Target companies & job sources (the dashboard's "Companies" screen, Phase F)."""
from collections.abc import Iterator
from datetime import datetime
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Response, status
from pydantic import BaseModel, ConfigDict, Field, HttpUrl
from sqlalchemy.orm import Session

from app.api.deps import get_current_user
from app.database.session import get_db
from app.integrations import HttpClient, SourceError, get_adapter
from app.integrations.detect import detect
from app.models import User
from app.services import company_service as cs
from app.services.sync_service import sync_source

router = APIRouter(tags=["companies"])


def get_http() -> Iterator[HttpClient]:
    with HttpClient() as http:
        yield http

# ---------------------------------------------------------------- schemas


class SourceOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: int
    company_id: int | None
    platform: str
    identifier: str
    config: dict[str, Any]
    enabled: bool
    last_attempt_at: datetime | None
    last_success_at: datetime | None
    last_error: str | None
    consecutive_failures: int


class CompanyOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: int
    name: str
    careers_url: str | None
    website: str | None
    notes: str | None
    enabled: bool
    sources: list[SourceOut]


class SourceIn(BaseModel):
    platform: str
    identifier: str = Field(min_length=1, max_length=100)
    config: dict[str, Any] | None = None
    enabled: bool = True


class CompanyIn(BaseModel):
    name: str = Field(min_length=1, max_length=255)
    careers_url: HttpUrl | None = None
    website: HttpUrl | None = None
    notes: str | None = Field(None, max_length=5000)
    enabled: bool = True
    sources: list[SourceIn] = []
    auto_detect: bool = Field(True, description="Detect the ATS from careers_url if no sources given")


class CompanyPatch(BaseModel):
    name: str | None = Field(None, min_length=1, max_length=255)
    careers_url: HttpUrl | None = None
    website: HttpUrl | None = None
    notes: str | None = Field(None, max_length=5000)
    enabled: bool | None = None


class SourcePatch(BaseModel):
    identifier: str | None = Field(None, min_length=1, max_length=100)
    config: dict[str, Any] | None = None
    enabled: bool | None = None


class CompanyCreated(BaseModel):
    company: CompanyOut
    detection: str | None = None


class DetectIn(BaseModel):
    url: HttpUrl


class Candidate(BaseModel):
    platform: str
    identifier: str
    config: dict[str, Any]
    open_jobs: int | None = None
    error: str | None = None


class SyncOut(BaseModel):
    ok: bool
    fetched: int
    created: int
    updated: int
    duplicates: int
    already_applied: int
    skipped: int
    closed: int
    error: str | None
    seconds: float

# ---------------------------------------------------------------- helpers


def _errors(fn):
    """Map service exceptions to HTTP errors."""
    try:
        return fn()
    except cs.NotFound as e:
        raise HTTPException(status.HTTP_404_NOT_FOUND, str(e))
    except cs.Conflict as e:
        raise HTTPException(status.HTTP_409_CONFLICT, str(e))
    except ValueError as e:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY, str(e))


def _str(url) -> str | None:
    return str(url) if url is not None else None


def _verify(http: HttpClient, platform: str, identifier: str, config: dict) -> Candidate:
    try:
        count = len(get_adapter(platform).fetch(http, identifier, config, None))
        return Candidate(platform=platform, identifier=identifier, config=config, open_jobs=count)
    except SourceError as e:
        return Candidate(platform=platform, identifier=identifier, config=config, error=str(e))

# ---------------------------------------------------------------- companies


@router.get("/companies", response_model=list[CompanyOut])
def list_companies(user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    return cs.list_companies(db, user.id)


@router.post("/companies", response_model=CompanyCreated, status_code=201)
def create_company(body: CompanyIn, user: User = Depends(get_current_user),
                   db: Session = Depends(get_db), http: HttpClient = Depends(get_http)):
    def run():
        company = cs.create_company(db, user.id, name=body.name, careers_url=_str(body.careers_url),
                                    website=_str(body.website), notes=body.notes,
                                    enabled=body.enabled)
        detection = None
        for s in body.sources:
            cs.add_source(db, user.id, company_id=company.id, platform=s.platform,
                          identifier=s.identifier, config=s.config, enabled=s.enabled)
        if not body.sources and body.careers_url and body.auto_detect:
            found = detect(http, str(body.careers_url))
            if found:
                d = found[0]
                cs.add_source(db, user.id, company_id=company.id, platform=d.platform,
                              identifier=d.identifier, config=d.config)
                detection = f"Detected {d.platform} board '{d.identifier}'"
            else:
                detection = ("Couldn't detect Greenhouse, Lever or Ashby from that page. "
                             "Add the source manually.")
        db.commit()
        db.refresh(company)
        return CompanyCreated(company=CompanyOut.model_validate(company), detection=detection)
    return _errors(run)


@router.patch("/companies/{company_id}", response_model=CompanyOut)
def update_company(company_id: int, body: CompanyPatch, user: User = Depends(get_current_user),
                   db: Session = Depends(get_db)):
    fields = body.model_dump(exclude_unset=True)
    for k in ("careers_url", "website"):
        if k in fields:
            fields[k] = _str(fields[k])

    def run():
        c = cs.update_company(db, user.id, company_id, **fields)
        db.commit()
        db.refresh(c)
        return c
    return _errors(run)


@router.delete("/companies/{company_id}", status_code=204)
def delete_company(company_id: int, user: User = Depends(get_current_user),
                   db: Session = Depends(get_db)):
    _errors(lambda: cs.delete_company(db, user.id, company_id))
    db.commit()
    return Response(status_code=204)


@router.post("/companies/{company_id}/sources", response_model=SourceOut, status_code=201)
def add_company_source(company_id: int, body: SourceIn, user: User = Depends(get_current_user),
                       db: Session = Depends(get_db)):
    def run():
        s = cs.add_source(db, user.id, company_id=company_id, platform=body.platform,
                          identifier=body.identifier, config=body.config, enabled=body.enabled)
        db.commit()
        return s
    return _errors(run)

# ---------------------------------------------------------------- sources


@router.get("/sources", response_model=list[SourceOut])
def list_sources(user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    return cs.list_sources(db, user.id)


@router.post("/sources", response_model=SourceOut, status_code=201)
def add_search_source(body: SourceIn, user: User = Depends(get_current_user),
                      db: Session = Depends(get_db)):
    """Search sources not tied to one company (Adzuna)."""
    def run():
        s = cs.add_source(db, user.id, platform=body.platform, identifier=body.identifier,
                          config=body.config, enabled=body.enabled)
        db.commit()
        return s
    return _errors(run)


@router.patch("/sources/{source_id}", response_model=SourceOut)
def update_source(source_id: int, body: SourcePatch, user: User = Depends(get_current_user),
                  db: Session = Depends(get_db)):
    def run():
        s = cs.update_source(db, user.id, source_id, **body.model_dump(exclude_unset=True))
        db.commit()
        db.refresh(s)
        return s
    return _errors(run)


@router.delete("/sources/{source_id}", status_code=204)
def delete_source(source_id: int, user: User = Depends(get_current_user),
                  db: Session = Depends(get_db)):
    _errors(lambda: cs.delete_source(db, user.id, source_id))
    db.commit()
    return Response(status_code=204)


@router.post("/sources/{source_id}/sync", response_model=SyncOut)
def sync_now(source_id: int, user: User = Depends(get_current_user),
             db: Session = Depends(get_db), http: HttpClient = Depends(get_http)):
    source = _errors(lambda: cs.get_source(db, user.id, source_id))
    return SyncOut(**{k: v for k, v in sync_source(db, source, http).as_dict().items()
                      if k in SyncOut.model_fields})


@router.post("/sources/detect", response_model=list[Candidate])
def detect_source(body: DetectIn, user: User = Depends(get_current_user),
                  http: HttpClient = Depends(get_http)):
    """Which ATS board does this careers URL use? Checks each candidate live."""
    return [_verify(http, d.platform, d.identifier, d.config) for d in detect(http, str(body.url))]
