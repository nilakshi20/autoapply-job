"""Explainable job scoring (pure functions; no DB, no model loading).

overall = weighted sum of five 0-1 components, then hard limits:

  role        30%  job title vs your target roles (embeddings + fuzzy text)
  semantic    25%  job description vs your resume/profile (embeddings)
  skills      25%  share of the job's required skills you have
  experience  10%  job's years vs your range (or seniority words in the title)
  location    10%  your cities / remote preference

Hard limits (a job can't score its way past these):
  - incompatible location        -> Not Relevant
  - role clearly different       -> Not Relevant
  - far too senior (5+ yrs over) -> Not Relevant
"""
from __future__ import annotations

from dataclasses import dataclass, field
from decimal import Decimal

import numpy as np
from rapidfuzz import fuzz

from app.models.enums import MatchCategory
from app.utils.normalize import (INDIAN_PLACES, NCR_CITIES, NormalizedLocation,
                                 normalize_location, normalize_title, seniority_markers)

SCORER_VERSION = "rules-v1"

WEIGHTS = {"role": 0.30, "semantic": 0.25, "skills": 0.25, "experience": 0.10,
           "location": 0.10}
THRESHOLDS = [(75, MatchCategory.EXCELLENT), (60, MatchCategory.GOOD),
              (45, MatchCategory.MODERATE)]
NOT_RELEVANT_CAP = 40.0

# Cosine similarity -> 0-1 (calibrated on real postings: unrelated roles sit
# around 0.1-0.3, closely related ones 0.6+)
ROLE_SIM_FLOOR, ROLE_SIM_CEIL = 0.30, 0.70
TEXT_SIM_FLOOR, TEXT_SIM_CEIL = 0.20, 0.65
ROLE_MIN_FOR_RELEVANT = 0.40


@dataclass
class Candidate:
    target_roles: list[str]
    skills: set[str]                       # canonical
    preferred_locations: list[str]
    work_modes: set[str]                   # remote / office / hybrid
    min_years: Decimal | None
    max_years: Decimal | None
    min_ctc_lpa: Decimal | None
    role_vectors: np.ndarray               # one row per target role
    profile_vector: np.ndarray             # resume + skills + roles
    resume_id: int | None = None
    profile_hash: str = ""
    _pref_cities: frozenset[str] = field(default=frozenset(), init=False)

    def __post_init__(self):
        cities: set[str] = set()
        for loc in self.preferred_locations:
            cities |= normalize_location(loc).cities
        if cities & (NCR_CITIES | {"delhi ncr"}):
            cities |= NCR_CITIES | {"delhi ncr"}
        self._pref_cities = frozenset(cities)


@dataclass
class JobFacts:
    title: str
    location: str | None
    work_mode: str | None
    experience_min: Decimal | None
    experience_max: Decimal | None
    salary_min: Decimal | None
    salary_max: Decimal | None
    salary_currency: str | None
    skills: set[str]                       # canonical, from title + description
    # None when embeddings were skipped (job already ruled out by location)
    title_vector: np.ndarray | None
    text_vector: np.ndarray | None


@dataclass
class MatchResult:
    score: float
    category: MatchCategory
    components: dict[str, float]
    details: dict
    matched_skills: list[str]
    missing_skills: list[str]
    experience_fit: str
    location_fit: str
    reasons: list[str]
    gated: bool = False          # a hard limit applied: can't be more than Not Relevant
    rule_score: float = 0.0      # score before any trained-model adjustment

# ---------------------------------------------------------------- components


def _scale(x: float, lo: float, hi: float) -> float:
    return float(min(1.0, max(0.0, (x - lo) / (hi - lo))))


# Words that make a title an engineering/technical role
ENGINEERING_WORDS = {"engineer", "developer", "programmer", "scientist", "sde", "swe",
                     "researcher", "mlops", "devops", "coder"}
# Job functions that are not engineering, whatever topic the title mentions
# ("GTM Lead, Agentic AI" is a sales job). Matched on normalized titles.
OTHER_FUNCTIONS = {
    "sales": "sales", "gtm": "sales", "account": "sales", "business development": "sales",
    "partnerships": "sales", "marketing": "marketing", "growth": "marketing",
    "recruiter": "recruiting", "recruitment": "recruiting", "talent": "recruiting",
    "human resources": "HR", "hr": "HR", "people": "HR", "finance": "finance",
    "accountant": "finance", "legal": "legal", "counsel": "legal", "compliance": "legal",
    "policy": "policy", "designer": "design", "product manager": "product management",
    "product management": "product management", "program manager": "program management",
    "project manager": "project management", "customer success": "customer success",
    "enablement": "enablement", "operations": "operations", "communications": "communications",
    "content": "content", "writer": "content", "executive assistant": "admin",
    "procurement": "procurement", "learning experience": "L&D",
}
# Generic words that don't say *which* engineering role
_GENERIC_ROLE_WORDS = ENGINEERING_WORDS | {"senior", "junior", "lead", "and", "of", "the"}
ROLE_KEYWORD_SCORE = 0.75
MIN_SKILLS_FOR_FULL_SCORE = 5


def _phrases(text: str, vocab) -> set[str]:
    padded = f" {text} "
    return {p for p in vocab if f" {p} " in padded}


_ROLE_PHRASES = ["machine learning", "deep learning", "back end", "front end", "full stack",
                 "data science", "computer vision"]


def role_keywords(target_roles: list[str]) -> set[str]:
    """Words/phrases that identify your roles: python, back end, machine learning, ai..."""
    words: set[str] = set()
    for r in target_roles:
        norm = f" {normalize_title(r)} "
        for phrase in _ROLE_PHRASES:
            if f" {phrase} " in norm:
                words.add(phrase)
                norm = norm.replace(f" {phrase} ", " ")
        words |= {w for w in norm.split() if w not in _GENERIC_ROLE_WORDS}
    return words


def role_component(c: Candidate, j: JobFacts) -> tuple[float, dict]:
    title = normalize_title(j.title)
    targets = " ".join(normalize_title(r) for r in c.target_roles)
    is_engineering = bool(set(title.split()) & ENGINEERING_WORDS)
    functions = {OTHER_FUNCTIONS[p] for p in _phrases(title, OTHER_FUNCTIONS)
                 if f" {p} " not in f" {targets} "}
    if functions and not is_engineering:
        return 0.0, {"closest_role": None, "cosine": 0.0, "fuzzy": 0,
                     "function": sorted(functions)[0]}

    sims = c.role_vectors @ j.title_vector if len(c.role_vectors) else np.array([0.0])
    best = int(np.argmax(sims))
    cos = float(sims[best])
    fuzzy = max((fuzz.token_set_ratio(title, normalize_title(r)) for r in c.target_roles),
                default=0)
    keywords = sorted(_phrases(title, role_keywords(c.target_roles))) if is_engineering else []
    score = max(_scale(cos, ROLE_SIM_FLOOR, ROLE_SIM_CEIL),
                1.0 if fuzzy >= 95 else 0.0,
                ROLE_KEYWORD_SCORE if keywords else 0.0)
    return score, {"closest_role": c.target_roles[best] if c.target_roles else None,
                   "cosine": round(cos, 3), "fuzzy": fuzzy, "keywords": keywords}


def semantic_component(c: Candidate, j: JobFacts) -> tuple[float, dict]:
    cos = float(c.profile_vector @ j.text_vector)
    return _scale(cos, TEXT_SIM_FLOOR, TEXT_SIM_CEIL), {"cosine": round(cos, 3)}


def skills_component(c: Candidate, j: JobFacts) -> tuple[float, list[str], list[str]]:
    """Share of the job's skills you have. A job naming only 1-2 skills can't
    give a full score: that's too little evidence."""
    matched = sorted(j.skills & c.skills)
    missing = sorted(j.skills - c.skills)
    if not j.skills:
        return 0.3, matched, missing          # job lists no recognisable skills
    return min(1.0, len(matched) / max(len(j.skills), MIN_SKILLS_FOR_FULL_SCORE)), matched, missing


_TOO_SENIOR_WORDS = {"staff", "principal", "lead", "head", "director", "manager", "vp", "chief"}


def experience_component(c: Candidate, j: JobFacts) -> tuple[float, str]:
    lo, hi = c.min_years, c.max_years
    jmin, jmax = j.experience_min, j.experience_max
    if jmin is not None and hi is not None:
        if jmin >= hi + 3:
            return 0.0, "too_senior"
        if jmin > hi:
            return 0.6, "stretch"
        if jmax is not None and lo is not None and jmax < lo:
            return 0.5, "too_junior"
        return 1.0, "fit"
    markers = seniority_markers(normalize_title(j.title))
    if markers & _TOO_SENIOR_WORDS:
        return 0.2, "likely_too_senior"
    if "senior" in markers:
        return 0.5, "likely_stretch"
    if markers & {"intern", "trainee"}:
        return 0.3, "too_junior"
    return 0.7, "unknown"


def location_component(c: Candidate, j: JobFacts) -> tuple[float, str]:
    loc: NormalizedLocation = normalize_location(j.location)
    raw = (j.location or "").lower()
    remote = loc.remote or j.work_mode == "remote"
    indian = bool(loc.cities & INDIAN_PLACES) or "india" in raw
    foreign = bool(loc.cities - INDIAN_PLACES)

    if loc.cities & c._pref_cities:
        if c.work_modes == {"remote"} and not remote:
            return 0.0, "office_not_wanted"
        return 1.0, "match"
    if remote:
        if "remote" not in c.work_modes:
            return 0.0, "remote_not_wanted"
        if foreign and not indian:
            return 0.0, "remote_other_country"
        return 0.9, "remote_ok"
    if loc.is_unknown:
        return 0.5, "unknown"
    return 0.0, "other_city"


def salary_check(c: Candidate, j: JobFacts) -> str:
    if c.min_ctc_lpa is None or j.salary_currency != "INR":
        return "unknown"
    floor = c.min_ctc_lpa * 100_000
    top = j.salary_max or j.salary_min
    if top is not None and top < floor:
        return "below_minimum"
    if j.salary_min is not None and j.salary_min >= floor:
        return "meets_minimum"
    return "unknown" if top is None else "overlaps"

# ---------------------------------------------------------------- overall


_LOCATION_TEXT = {
    "match": "in your preferred location", "remote_ok": "remote (allowed)",
    "unknown": "location not stated", "other_city": "office in a city you didn't choose",
    "remote_other_country": "remote but limited to another country",
    "remote_not_wanted": "remote, but you didn't choose remote",
    "office_not_wanted": "office-based, but you chose remote only",
}
_EXPERIENCE_TEXT = {
    "fit": "experience requirement fits", "stretch": "asks for slightly more experience",
    "too_senior": "asks for far more experience", "too_junior": "aimed at less experience",
    "likely_too_senior": "title suggests a senior/lead role",
    "likely_stretch": "title says Senior", "unknown": "experience not stated",
}


def score_job(c: Candidate, j: JobFacts) -> MatchResult:
    if j.title_vector is None or j.text_vector is None:
        role, role_d = 0.0, {"closest_role": None, "cosine": 0.0, "fuzzy": 0, "skipped": True}
        semantic, sem_d = 0.0, {"cosine": 0.0, "skipped": True}
    else:
        role, role_d = role_component(c, j)
        semantic, sem_d = semantic_component(c, j)
    skills, matched, missing = skills_component(c, j)
    experience, exp_fit = experience_component(c, j)
    location, loc_fit = location_component(c, j)
    salary = salary_check(c, j)

    comps = {"role": role, "semantic": semantic, "skills": skills,
             "experience": experience, "location": location}
    score = 100 * sum(WEIGHTS[k] * v for k, v in comps.items())
    reasons: list[str] = []
    if salary == "below_minimum":
        score -= 10
        reasons.append("listed salary is below your minimum CTC")

    gated = None
    if location == 0.0:
        gated = _LOCATION_TEXT[loc_fit]
    elif role_d.get("function"):
        gated = f"{role_d['function']} role, not engineering"
    elif role < ROLE_MIN_FOR_RELEVANT:
        gated = f"role differs from your targets (closest: {role_d['closest_role']})"
    elif exp_fit == "too_senior":
        gated = _EXPERIENCE_TEXT[exp_fit]
    if gated:
        score = min(score, NOT_RELEVANT_CAP)
        reasons.insert(0, f"Not relevant: {gated}")

    score = round(max(0.0, min(100.0, score)), 2)
    category = _categorize(score, bool(gated))

    if role_d.get("closest_role"):
        reasons.append(f"role closest to '{role_d['closest_role']}' ({role:.0%})"
                       + (f", title mentions {', '.join(role_d['keywords'])}"
                          if role_d.get("keywords") else ""))
    reasons.append(f"skills: {len(matched)} of {len(matched) + len(missing)} required"
                   if matched or missing else "no specific skills listed")
    reasons.append(_EXPERIENCE_TEXT[exp_fit])
    reasons.append(_LOCATION_TEXT[loc_fit])

    return MatchResult(
        score=score, category=category,
        components={k: round(v, 3) for k, v in comps.items()},
        details={"role": role_d, "semantic": sem_d, "salary": salary},
        matched_skills=matched, missing_skills=missing,
        experience_fit=exp_fit, location_fit=loc_fit, reasons=reasons,
        gated=bool(gated), rule_score=score,
    )


def _categorize(score: float, gated: bool) -> MatchCategory:
    if gated:
        return MatchCategory.NOT_RELEVANT
    return next((cat for t, cat in THRESHOLDS if score >= t), MatchCategory.NOT_RELEVANT)


MODEL_WEIGHT = 0.5


def blend_with_model(result: MatchResult, probability: float) -> MatchResult:
    """Mix in your trained classifier's probability. Hard limits still win."""
    score = (1 - MODEL_WEIGHT) * result.rule_score + MODEL_WEIGHT * 100 * probability
    if result.gated:
        score = min(score, NOT_RELEVANT_CAP)
    score = round(max(0.0, min(100.0, score)), 2)
    result.score = score
    result.category = _categorize(score, result.gated)
    result.reasons.append(f"your trained model: {probability:.0%} likely relevant")
    return result
