"""Upload, parse and manage resumes (private to their owner)."""
from __future__ import annotations

import hashlib
import re
from datetime import datetime, timezone

from sqlalchemy import select, update
from sqlalchemy.orm import Session

from app.config.settings import settings
from app.core.storage import LocalStorage, get_storage
from app.ml.resume_parser import CONTENT_TYPES, detect_kind, parse_resume
from app.models import Resume


class ResumeNotFound(Exception):
    pass


def _safe_filename(name: str) -> str:
    name = re.split(r"[\\/]", name or "resume")[-1]
    return re.sub(r"[^\w.\- ]", "_", name)[:255] or "resume"


def upload_resume(db: Session, user_id: int, filename: str, data: bytes, *,
                  label: str | None = None, make_default: bool = True,
                  storage: LocalStorage | None = None) -> Resume:
    """Validate, store privately, parse. Raises InvalidResume for bad files.
    Re-uploading an identical file returns the existing resume."""
    storage = storage or get_storage()
    kind = detect_kind(filename, data, settings.MAX_RESUME_BYTES)
    sha = hashlib.sha256(data).hexdigest()

    existing = db.scalar(select(Resume).where(Resume.user_id == user_id, Resume.sha256 == sha))
    if existing:
        if make_default:
            set_default(db, user_id, existing.id)
        return existing

    parsed = parse_resume(kind, data)          # parse before storing: reject bad files early
    key = f"resumes/{user_id}/{sha}.{kind}"
    storage.put(key, data)
    resume = Resume(
        user_id=user_id, label=(label or _safe_filename(filename))[:100],
        original_filename=_safe_filename(filename), storage_key=key,
        content_type=CONTENT_TYPES[kind], size_bytes=len(data), sha256=sha,
        parsed_text=parsed.text or None, parsed_skills=parsed.skills,
        parsed_experience_years=parsed.experience_years, parse_warning=parsed.warning,
        parsed_at=datetime.now(timezone.utc),
    )
    db.add(resume)
    db.flush()
    if make_default or not db.scalar(select(Resume.id).where(
            Resume.user_id == user_id, Resume.is_default.is_(True))):
        set_default(db, user_id, resume.id)
    return resume


def list_resumes(db: Session, user_id: int) -> list[Resume]:
    return list(db.scalars(select(Resume).where(Resume.user_id == user_id)
                           .order_by(Resume.created_at.desc())))


def get_resume(db: Session, user_id: int, resume_id: int) -> Resume:
    r = db.get(Resume, resume_id)
    if r is None or r.user_id != user_id:
        raise ResumeNotFound("Resume not found")
    return r


def default_resume(db: Session, user_id: int) -> Resume | None:
    return db.scalar(select(Resume).where(Resume.user_id == user_id,
                                          Resume.is_default.is_(True)))


def set_default(db: Session, user_id: int, resume_id: int) -> Resume:
    r = get_resume(db, user_id, resume_id)
    db.execute(update(Resume).where(Resume.user_id == user_id, Resume.is_default.is_(True))
               .values(is_default=False))
    db.flush()
    r.is_default = True
    db.flush()
    return r


def delete_resume(db: Session, user_id: int, resume_id: int,
                  storage: LocalStorage | None = None) -> None:
    r = get_resume(db, user_id, resume_id)
    key, was_default = r.storage_key, r.is_default
    db.delete(r)
    db.flush()
    (storage or get_storage()).delete(key)
    if was_default:
        newest = db.scalar(select(Resume).where(Resume.user_id == user_id)
                           .order_by(Resume.created_at.desc()).limit(1))
        if newest:
            newest.is_default = True
            db.flush()
