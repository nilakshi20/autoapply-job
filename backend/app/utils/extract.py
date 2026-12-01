"""Pull structured facts (experience, salary, work mode) out of job text.

Conservative: return None rather than guess. Phase D's matching treats
None as "unknown", not as a mismatch.
"""
import re
from decimal import Decimal

_NUM = r"(\d{1,2}(?:\.\d)?)"
_YEARS = r"(?:years?|yrs?)"
_DASH = r"\s*(?:-|–|—|to)\s*"

_EXPERIENCE_PATTERNS = [
    # "2-4 years", "2 to 4 yrs", "2+ - 5 years"
    (re.compile(_NUM + r"\s*\+?" + _DASH + _NUM + r"\s*\+?\s*" + _YEARS, re.I), "range"),
    # "minimum 3 years", "at least 2 years"
    (re.compile(r"(?:minimum|min\.?|at\s+least)\s*(?:of\s*)?" + _NUM + r"\s*\+?\s*" + _YEARS, re.I), "min"),
    # "3+ years"
    (re.compile(_NUM + r"\s*\+\s*" + _YEARS, re.I), "min"),
    # "3 years of experience", "3 yrs exp"
    (re.compile(_NUM + r"\s*" + _YEARS + r"\s*(?:of\s+)?(?:[\w-]+\s+){0,3}?(?:experience|exp\b)", re.I), "min"),
]
_MAX_SENSIBLE_YEARS = Decimal(30)


def parse_experience(text: str | None) -> tuple[Decimal | None, Decimal | None]:
    """(min_years, max_years) from the first experience requirement found."""
    if not text:
        return None, None
    for pattern, kind in _EXPERIENCE_PATTERNS:
        m = pattern.search(text)
        if not m:
            continue
        lo = Decimal(m.group(1))
        hi = Decimal(m.group(2)) if kind == "range" else None
        if lo > _MAX_SENSIBLE_YEARS or (hi is not None and (hi > _MAX_SENSIBLE_YEARS or hi < lo)):
            continue
        return lo, hi
    return None, None


_LPA = re.compile(
    r"(?:₹|rs\.?|inr)?\s*" + r"(\d{1,3}(?:\.\d{1,2})?)" + _DASH + r"(?:₹|rs\.?|inr)?\s*"
    + r"(\d{1,3}(?:\.\d{1,2})?)\s*(?:lpa|l\.p\.a\.?|lakhs?|lacs?)\b", re.I)
_LAKH = Decimal(100_000)


def parse_lpa_salary(text: str | None) -> tuple[Decimal | None, Decimal | None]:
    """Indian 'X-Y LPA' / 'X to Y lakhs' -> annual INR (min, max)."""
    if not text:
        return None, None
    m = _LPA.search(text)
    if not m:
        return None, None
    lo, hi = Decimal(m.group(1)), Decimal(m.group(2))
    if hi < lo or hi > 500:
        return None, None
    return lo * _LAKH, hi * _LAKH


def work_mode_from_text(*texts: str | None) -> str | None:
    blob = " ".join(t for t in texts if t).lower()
    if not blob:
        return None
    if "hybrid" in blob:
        return "hybrid"
    if re.search(r"\bremote\b|work from home|\bwfh\b", blob):
        return "remote"
    if re.search(r"\bon-?site\b|in[- ]office|work from office", blob):
        return "onsite"
    return None
