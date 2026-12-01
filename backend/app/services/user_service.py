import json
from pathlib import Path

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.core.security import DUMMY_HASH, hash_password, verify_password
from app.models import Profile, User

DEFAULT_PROFILE_FILE = Path(__file__).resolve().parents[2] / "seed" / "default_profile.json"
_PROFILE_FIELDS = {"target_roles", "skills", "preferred_locations", "work_modes",
                   "min_experience_years", "max_experience_years", "min_ctc_lpa",
                   "daily_target"}


def get_user_by_email(db: Session, email: str) -> User | None:
    return db.scalar(select(User).where(func.lower(User.email) == email.strip().lower()))


def create_user(db: Session, email: str, password: str,
                profile_seed: Path | None = DEFAULT_PROFILE_FILE) -> User:
    """Create a user plus their profile (seeded from a JSON file, then edited
    in the dashboard). Does not commit."""
    email = email.strip()
    if "@" not in email:
        raise ValueError("Invalid email")
    if get_user_by_email(db, email):
        raise ValueError("A user with this email already exists")
    user = User(email=email, password_hash=hash_password(password))
    db.add(user)
    db.flush()

    seed = {}
    if profile_seed and profile_seed.exists():
        seed = {k: v for k, v in json.loads(profile_seed.read_text(encoding="utf-8")).items()
                if k in _PROFILE_FIELDS}
    db.add(Profile(user_id=user.id, **seed))
    db.flush()
    return user


def authenticate(db: Session, email: str, password: str) -> User | None:
    user = get_user_by_email(db, email)
    if user is None:
        verify_password(password, DUMMY_HASH)  # same timing as a real check
        return None
    if not user.is_active or not verify_password(password, user.password_hash):
        return None
    return user
