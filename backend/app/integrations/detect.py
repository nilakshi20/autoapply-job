"""Work out which ATS a company uses from a careers-page URL.

1. The URL itself is an ATS board (jobs.lever.co/acme, boards.greenhouse.io/acme...).
2. Otherwise fetch the page once (public HTML, no JS) and look for an embedded
   board link/script (common on custom career sites).
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from urllib.parse import parse_qs, urlsplit

from app.integrations.base import HttpClient, SourceError
from app.models.enums import Platform

IDENTIFIER_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,99}$")
_RESERVED = {"embed", "v0", "v1", "api", "jobs", "job_board", "posting-api", "job-board",
             "js", "static", "assets", "careers"}
MAX_PAGE_BYTES = 2_000_000


@dataclass(frozen=True)
class Detected:
    platform: Platform
    identifier: str
    config: dict = field(default_factory=dict)


def _valid(identifier: str | None) -> bool:
    return bool(identifier) and identifier.lower() not in _RESERVED \
        and bool(IDENTIFIER_RE.match(identifier))


def detect_from_url(url: str) -> Detected | None:
    parts = urlsplit(url.strip() if "://" in url else "https://" + url.strip())
    host = parts.netloc.lower().removeprefix("www.")
    segs = [s for s in parts.path.split("/") if s]
    query = parse_qs(parts.query)

    if host in ("boards.greenhouse.io", "job-boards.greenhouse.io"):
        token = (query.get("for") or [None])[0] if segs[:1] == ["embed"] else (segs or [None])[0]
        return Detected(Platform.GREENHOUSE, token) if _valid(token) else None
    if host == "boards-api.greenhouse.io" and segs[:2] == ["v1", "boards"] and len(segs) > 2:
        return Detected(Platform.GREENHOUSE, segs[2]) if _valid(segs[2]) else None
    if host in ("jobs.lever.co", "jobs.eu.lever.co"):
        cfg = {"region": "eu"} if ".eu." in host else {}
        return Detected(Platform.LEVER, segs[0], cfg) if segs and _valid(segs[0]) else None
    if host in ("api.lever.co", "api.eu.lever.co") and segs[:2] == ["v0", "postings"] and len(segs) > 2:
        cfg = {"region": "eu"} if ".eu." in host else {}
        return Detected(Platform.LEVER, segs[2], cfg) if _valid(segs[2]) else None
    if host == "jobs.ashbyhq.com":
        return Detected(Platform.ASHBY, segs[0]) if segs and _valid(segs[0]) else None
    if host == "api.ashbyhq.com" and segs[:2] == ["posting-api", "job-board"] and len(segs) > 2:
        return Detected(Platform.ASHBY, segs[2]) if _valid(segs[2]) else None
    return None


_EMBED_PATTERNS = [
    re.compile(r"(?:boards|job-boards)\.greenhouse\.io/embed/job_board(?:/js)?\?for=([A-Za-z0-9._-]+)"),
    re.compile(r"boards-api\.greenhouse\.io/v1/boards/([A-Za-z0-9._-]+)"),
    re.compile(r"(?:boards|job-boards)\.greenhouse\.io/([A-Za-z0-9._-]+)"),
    re.compile(r"jobs\.(?:eu\.)?lever\.co/([A-Za-z0-9._-]+)"),
    re.compile(r"api\.(?:eu\.)?lever\.co/v0/postings/([A-Za-z0-9._-]+)"),
    re.compile(r"jobs\.ashbyhq\.com/([A-Za-z0-9._-]+)"),
    re.compile(r"api\.ashbyhq\.com/posting-api/job-board/([A-Za-z0-9._-]+)"),
]


def detect_from_html(markup: str) -> list[Detected]:
    """All distinct boards referenced in a page, in order of appearance."""
    found: list[Detected] = []
    for m in sorted((m for p in _EMBED_PATTERNS for m in p.finditer(markup)),
                    key=lambda m: m.start()):
        d = detect_from_url(m.group(0))
        if d and d not in found:
            found.append(d)
    return found


def detect(http: HttpClient, url: str) -> list[Detected]:
    """Candidates for a careers URL (empty if nothing recognisable)."""
    direct = detect_from_url(url)
    if direct:
        return [direct]
    page_url = url if "://" in url else "https://" + url
    try:
        resp = http.get(page_url)
    except SourceError:
        return []
    final = detect_from_url(str(resp.url))   # redirected straight to a board
    if final:
        return [final]
    return detect_from_html(resp.text[:MAX_PAGE_BYTES])
