"""Resume upload & management. Files are private; text is never returned in lists."""
from datetime import datetime
from decimal import Decimal

from fastapi import APIRouter, Depends, File, Form, HTTPException, Response, UploadFile
from pydantic import BaseModel, ConfigDict
from sqlalchemy.orm import Session

from app.api.deps import get_current_user
from app.config.settings import settings
from app.database.session import get_db
from app.ml.resume_parser import InvalidResume
from app.models import User
from app.services import resume_service as rs

router = APIRouter(prefix="/resumes", tags=["resumes"])


class ResumeOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: int
    label: str
    original_filename: str
    content_type: str
    size_bytes: int
    is_default: bool
    parsed_skills: list[str]
    parsed_experience_years: Decimal | None
    parse_warning: str | None
    created_at: datetime


def _not_found(fn):
    try:
        return fn()
    except rs.ResumeNotFound as e:
        raise HTTPException(404, str(e))


@router.post("", response_model=ResumeOut, status_code=201)
async def upload(file: UploadFile = File(...), label: str | None = Form(None),
                 make_default: bool = Form(True), user: User = Depends(get_current_user),
                 db: Session = Depends(get_db)):
    data = await file.read(settings.MAX_RESUME_BYTES + 1)   # never read unbounded input
    try:
        resume = rs.upload_resume(db, user.id, file.filename or "resume", data,
                                  label=label, make_default=make_default)
    except InvalidResume as e:
        raise HTTPException(422, str(e))
    db.commit()
    db.refresh(resume)
    return resume


@router.get("", response_model=list[ResumeOut])
def list_resumes(user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    return rs.list_resumes(db, user.id)


@router.post("/{resume_id}/default", response_model=ResumeOut)
def make_default(resume_id: int, user: User = Depends(get_current_user),
                 db: Session = Depends(get_db)):
    r = _not_found(lambda: rs.set_default(db, user.id, resume_id))
    db.commit()
    db.refresh(r)
    return r


@router.delete("/{resume_id}", status_code=204)
def delete(resume_id: int, user: User = Depends(get_current_user),
           db: Session = Depends(get_db)):
    _not_found(lambda: rs.delete_resume(db, user.id, resume_id))
    db.commit()
    return Response(status_code=204)
