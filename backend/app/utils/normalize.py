"""Pure normalization helpers used for duplicate detection.

Everything here is deterministic and has no DB access, so it is unit-tested
directly (tests/test_normalize.py).
"""
from __future__ import annotations

import hashlib
import re
import unicodedata
from dataclasses import dataclass
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit

# ---------------------------------------------------------------- basics


def _fold(text: str) -> str:
    return unicodedata.normalize("NFKD", text).encode("ascii", "ignore").decode()


def basic(text: str | None) -> str:
    """Lowercase, ASCII, '&' -> 'and', punctuation -> spaces (keeps c++ / c#)."""
    s = _fold(text or "").lower().replace("&", " and ")
    s = re.sub(r"[^a-z0-9+#]+", " ", s)
    return " ".join(s.split())


_BRACKETS = re.compile(r"\([^)]*\)|\[[^\]]*\]|\{[^}]*\}")

# ---------------------------------------------------------------- company

# Legal-form suffixes, stripped from the end only
_COMPANY_SUFFIXES = {
    "pvt", "private", "ltd", "limited", "inc", "incorporated", "llc", "llp",
    "plc", "corp", "corporation", "co", "company", "gmbh", "pte", "ag", "bv",
}
# Generic words dropped for the fuzzy "core" comparison only
_COMPANY_DESCRIPTORS = {
    "the", "technologies", "technology", "tech", "solutions", "solution",
    "services", "software", "systems", "labs", "lab", "india", "global",
    "group", "consulting", "infotech", "digital", "ai", "io", "hq",
}


def normalize_company(name: str | None) -> str:
    tokens = basic(_BRACKETS.sub(" ", name or "")).split()
    while tokens and tokens[-1] in _COMPANY_SUFFIXES:
        tokens.pop()
    if tokens and tokens[0] == "the":
        tokens.pop(0)
    return " ".join(tokens)


def company_core(normalized: str) -> str:
    """'abc technologies' -> 'abc'. Falls back to the full name if nothing is left."""
    core = [t for t in normalized.split() if t not in _COMPANY_DESCRIPTORS]
    return " ".join(core) or normalized

# ---------------------------------------------------------------- title


_TITLE_EXPANSIONS = {
    "sr": "senior", "snr": "senior", "jr": "junior",
    "dev": "engineer", "devs": "engineer",
    "engg": "engineer", "engr": "engineer", "eng": "engineer",
    "mgr": "manager", "ml": "machine learning", "genai": "generative ai",
    "gen": "generative", "swe": "software engineer",
    "sde": "software development engineer", "fullstack": "full stack",
    "backend": "back end", "frontend": "front end",
    # Used interchangeably in job titles; merged so they compare as equal
    "developer": "engineer", "developers": "engineer", "engineers": "engineer",
}
_TITLE_MULTIWORD = {"back-end": "back end", "front-end": "front end", "full-stack": "full stack"}

# Seniority/level markers: titles with different markers are different roles
_SENIORITY = {
    "intern", "trainee", "junior", "associate", "senior", "lead", "principal",
    "staff", "head", "manager", "director", "vp", "chief",
    "i", "ii", "iii", "iv", "l1", "l2", "l3", "l4", "l5", "1", "2", "3", "4",
}

_WORK_MODE_WORDS = {"remote", "hybrid", "onsite", "on", "site", "office", "wfh",
                    "work", "from", "home", "anywhere", "in", "only", "permanent",
                    "full", "time", "fulltime", "contract", "immediate", "joiner",
                    "joiners", "urgent", "hiring", "opening"}
_TITLE_SEPARATORS = re.compile(r"\s+[-|–—:]\s+|\s*\|\s*")


def _is_noise_segment(segment: str) -> bool:
    """A trailing title segment like 'Noida', 'Remote', '2-4 yrs', 'REQ-1234'."""
    tokens = basic(segment).split()
    if not tokens:
        return True
    noise = 0
    for t in tokens:
        if (t in _WORK_MODE_WORDS or t in _KNOWN_PLACES or t in _DROP_PLACE_WORDS
                or re.fullmatch(r"[a-z]*\d+[a-z\d]*", t)
                or t in {"yrs", "yr", "years", "year", "exp", "experience", "to",
                         "req", "job", "id", "ref", "lpa", "ctc"}):
            noise += 1
    return noise == len(tokens)


def _bracket(m: re.Match) -> str:
    """Drop '(Remote)', '(2-4 yrs)', '[Noida]'; keep '(NLP)', '(Weekend Shift)'."""
    inner = m.group(0)[1:-1]
    return " " if _is_noise_segment(inner) else f" {inner} "


def normalize_title(title: str | None) -> str:
    raw = _BRACKETS.sub(_bracket, title or "")
    for k, v in _TITLE_MULTIWORD.items():
        raw = re.sub(k, v, raw, flags=re.IGNORECASE)
    segments = _TITLE_SEPARATORS.split(raw)
    kept = [segments[0]] + [s for s in segments[1:] if not _is_noise_segment(s)]
    words: list[str] = []
    for t in basic(" ".join(kept)).split():
        words.extend(_TITLE_EXPANSIONS.get(t, t).split())
    return " ".join(words)


def seniority_markers(normalized_title: str) -> frozenset[str]:
    return frozenset(t for t in normalized_title.split() if t in _SENIORITY)

# ---------------------------------------------------------------- location


_CITY_ALIASES = {
    "gurgaon": "gurugram", "new delhi": "delhi", "bangalore": "bengaluru",
    "bombay": "mumbai", "calcutta": "kolkata", "madras": "chennai",
    "poona": "pune", "noida sector": "noida", "greater noida west": "greater noida",
    "ncr": "delhi ncr", "delhi ncr": "delhi ncr", "national capital region": "delhi ncr",
    "trivandrum": "thiruvananthapuram",
}
NCR_CITIES = frozenset({"delhi", "noida", "greater noida", "gurugram",
                        "ghaziabad", "faridabad"})
_REGION_NCR = "delhi ncr"
_KNOWN_PLACES = (set(_CITY_ALIASES) | set(_CITY_ALIASES.values()) | NCR_CITIES
                 | {"mumbai", "pune", "hyderabad", "chennai", "kolkata", "bengaluru",
                    "ahmedabad", "jaipur", "chandigarh", "mohali", "indore", "kochi",
                    "coimbatore", "nagpur", "lucknow", "bhubaneswar", "delhi", "ncr"})
# Indian cities/regions we recognise (used to tell India-remote from abroad-remote)
INDIAN_PLACES = frozenset(_KNOWN_PLACES)
_REMOTE_WORDS = {"remote", "wfh", "work from home", "anywhere", "worldwide",
                 "remote india", "india remote", "fully remote"}
_DROP_PLACE_WORDS = {
    "india", "in", "ind", "uttar", "pradesh", "up", "haryana", "karnataka",
    "maharashtra", "telangana", "tamil", "nadu", "west", "bengal", "gujarat",
    "rajasthan", "kerala", "punjab", "hybrid", "onsite", "office", "on", "site",
    "sector", "sec", "area", "region", "and", "or", "multiple", "locations",
    "location",
}
_LOCATION_SPLIT = re.compile(r"[,/;|]|\s+or\s+|\s+and\s+|\s+-\s+")


@dataclass(frozen=True)
class NormalizedLocation:
    cities: frozenset[str]
    remote: bool

    @property
    def key(self) -> str:
        parts = sorted(self.cities)
        if self.remote:
            parts.append("remote")
        return "|".join(parts)

    @property
    def is_unknown(self) -> bool:
        return not self.cities and not self.remote


def normalize_location(location: str | None) -> NormalizedLocation:
    text = _fold(location or "").lower()
    remote = any(w in text for w in ("remote", "work from home", "wfh", "anywhere"))
    cities: set[str] = set()
    for part in _LOCATION_SPLIT.split(text):
        p = basic(part)
        if not p or p in _REMOTE_WORDS:
            continue
        if p in _CITY_ALIASES:
            cities.add(_CITY_ALIASES[p])
            continue
        tokens = [t for t in p.split() if t not in _DROP_PLACE_WORDS
                  and t not in {"remote", "wfh"} and not t.isdigit()]
        name = " ".join(tokens)
        if name:
            cities.add(_CITY_ALIASES.get(name, name))
    return NormalizedLocation(frozenset(cities), remote)


def locations_compatible(a: NormalizedLocation, b: NormalizedLocation) -> bool:
    """Could these two postings be the same opening, location-wise?

    Lenient on purpose (fail closed): unknown or remote on either side is
    compatible, "Delhi NCR" covers its cities, otherwise the cities must overlap.
    """
    if a.is_unknown or b.is_unknown or a.remote or b.remote:
        return True
    if a.cities & b.cities:
        return True

    def expand(c: frozenset[str]) -> frozenset[str]:
        return c | NCR_CITIES if _REGION_NCR in c else c

    return bool(expand(a.cities) & expand(b.cities))

# ---------------------------------------------------------------- URL


# Query parameters that identify the job (all others are tracking noise)
_ID_PARAMS = {"gh_jid", "jobid", "job_id", "jk", "currentjobid", "id", "vjk"}


def canonicalize_url(url: str | None) -> str | None:
    if not url or not url.strip():
        return None
    parts = urlsplit(url.strip())
    if not parts.scheme or not parts.netloc:
        return None
    host = parts.netloc.lower()
    if host.startswith("www."):
        host = host[4:]
    query = urlencode(sorted((k, v) for k, v in parse_qsl(parts.query)
                             if k.lower() in _ID_PARAMS))
    path = re.sub(r"/{2,}", "/", parts.path).rstrip("/") or "/"
    return urlunsplit(("https", host, path, query, ""))

# ---------------------------------------------------------------- identity


@dataclass(frozen=True)
class RoleSignature:
    """Everything duplicate detection compares, for one posting."""
    company: str
    company_core: str
    title: str
    location: NormalizedLocation

    @property
    def seniority(self) -> frozenset[str]:
        return seniority_markers(self.title)

    @property
    def identity_key(self) -> str:
        return f"{self.company}::{self.title}::{self.location.key}"

    @property
    def identity_hash(self) -> str:
        return hashlib.sha256(self.identity_key.encode()).hexdigest()


def role_signature(company: str, title: str, location: str | None) -> RoleSignature:
    comp = normalize_company(company)
    if not comp:
        raise ValueError(f"Company name is empty after normalization: {company!r}")
    norm_title = normalize_title(title)
    if not norm_title:
        raise ValueError(f"Job title is empty after normalization: {title!r}")
    return RoleSignature(comp, company_core(comp), norm_title, normalize_location(location))
