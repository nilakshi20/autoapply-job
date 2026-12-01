from datetime import datetime, timezone
from decimal import Decimal, InvalidOperation

from app.services.job_service import JobPosting
from app.utils.extract import parse_experience, parse_lpa_salary, work_mode_from_text

MAX_DESCRIPTION_CHARS = 20_000


def parse_datetime(value) -> datetime | None:
    if value in (None, ""):
        return None
    try:
        if isinstance(value, (int, float)):         # epoch milliseconds (Lever)
            return datetime.fromtimestamp(value / 1000, tz=timezone.utc)
        dt = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
        return dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)
    except (ValueError, OverflowError, OSError):
        return None


def to_decimal(value) -> Decimal | None:
    if value in (None, ""):
        return None
    try:
        d = Decimal(str(value))
    except InvalidOperation:
        return None
    return d if d > 0 else None


def join_locations(*locations: str | None) -> str | None:
    seen: list[str] = []
    for loc in locations:
        loc = (loc or "").strip()
        if loc and loc not in seen:
            seen.append(loc)
    return " / ".join(seen)[:255] or None


def enrich(p: JobPosting) -> JobPosting:
    """Fill fields the platform didn't give us structurally, from the text."""
    if p.description:
        p.description = p.description[:MAX_DESCRIPTION_CHARS]
    if p.experience_min_years is None and p.experience_max_years is None:
        p.experience_min_years, p.experience_max_years = parse_experience(p.description)
    if p.salary_min is None and p.salary_max is None:
        lo, hi = parse_lpa_salary(p.description)
        if lo is not None:
            p.salary_min, p.salary_max, p.salary_currency = lo, hi, "INR"
    if p.work_mode is None:
        p.work_mode = work_mode_from_text(p.location, p.title)
    p.title = p.title.strip()[:255]
    p.company_name = p.company_name.strip()[:255]
    return p
