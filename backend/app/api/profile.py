"""Your job-search profile (roles, skills, location, experience, CTC, target)."""
from decimal import Decimal
from typing import Literal

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.api.deps import get_current_user
from app.database.session import get_db
from app.models import Profile, User

router = APIRouter(prefix="/profile", tags=["profile"])

ShortText = Field(min_length=1, max_length=100)


class ProfileIO(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    target_roles: list[str] = Field(min_length=1, max_length=20)
    skills: list[str] = Field(default_factory=list, max_length=150)
    preferred_locations: list[str] = Field(default_factory=list, max_length=10)
    work_modes: list[Literal["remote", "office", "hybrid"]] = Field(min_length=1)
    min_experience_years: Decimal | None = Field(None, ge=0, le=50)
    max_experience_years: Decimal | None = Field(None, ge=0, le=50)
    min_ctc_lpa: Decimal | None = Field(None, ge=0, le=1000)
    daily_target: int = Field(50, ge=1, le=200)

    @field_validator("target_roles", "skills", "preferred_locations")
    @classmethod
    def _clean(cls, values: list[str]) -> list[str]:
        out: list[str] = []
        for v in values:
            v = v.strip()
            if not v or len(v) > 100:
                raise ValueError("Each entry must be 1-100 characters")
            if v.lower() not in {o.lower() for o in out}:
                out.append(v)
        return out

    @model_validator(mode="after")
    def _range(self):
        if (self.min_experience_years is not None and self.max_experience_years is not None
                and self.min_experience_years > self.max_experience_years):
            raise ValueError("min_experience_years can't be above max_experience_years")
        self.work_modes = sorted(set(self.work_modes))
        return self


def _profile(db: Session, user: User) -> Profile:
    p = db.scalar(select(Profile).where(Profile.user_id == user.id))
    if p is None:
        raise HTTPException(404, "Profile not found")
    return p


@router.get("", response_model=ProfileIO)
def get_profile(user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    return _profile(db, user)


@router.put("", response_model=ProfileIO)
def update_profile(body: ProfileIO, user: User = Depends(get_current_user),
                   db: Session = Depends(get_db)):
    """Saving changes makes every job's score stale; the next matching run
    rescores them with the new preferences."""
    p = _profile(db, user)
    for field, value in body.model_dump().items():
        setattr(p, field, value)
    db.commit()
    db.refresh(p)
    return p
