"""Lever public Postings API (no key needed).

GET https://api.lever.co/v0/postings/{site}?mode=json&skip=N&limit=M
(EU-hosted accounts: api.eu.lever.co; set config {"region": "eu"}.)
"""
from app.integrations.base import HttpClient, SourceError
from app.integrations.common import enrich, join_locations, parse_datetime, to_decimal
from app.models.enums import Platform
from app.services.job_service import JobPosting
from app.utils.html_text import html_to_text

HOSTS = {"global": "api.lever.co", "eu": "api.eu.lever.co"}
PAGE_SIZE = 100
MAX_PAGES = 50
_WORK_MODES = {"remote": "remote", "hybrid": "hybrid", "onsite": "onsite"}


class LeverAdapter:
    platform = Platform.LEVER
    full_snapshot = True

    def fetch(self, http: HttpClient, identifier, config, company_name):
        host = HOSTS.get((config or {}).get("region", "global"), HOSTS["global"])
        url = f"https://{host}/v0/postings/{identifier}"
        postings: list[JobPosting] = []
        for page in range(MAX_PAGES):
            data = http.get_json(url, {"mode": "json", "skip": page * PAGE_SIZE,
                                       "limit": PAGE_SIZE})
            if not isinstance(data, list):
                raise SourceError("Unexpected Lever response shape")
            postings += [self._parse(p, identifier, company_name) for p in data]
            if len(data) < PAGE_SIZE:
                return postings
        raise SourceError(f"Lever board has more than {MAX_PAGES * PAGE_SIZE} postings")

    @staticmethod
    def _parse(p: dict, site: str, company_name: str | None) -> JobPosting:
        cats = p.get("categories") or {}
        sections = [p.get("descriptionPlain")]
        for block in p.get("lists") or []:
            body = html_to_text(block.get("content"))
            sections.append(f"{block.get('text', '')}\n{body or ''}".strip())
        sections.append(p.get("additionalPlain"))
        description = "\n\n".join(s for s in sections if s) or None

        salary = p.get("salaryRange") or {}
        yearly = salary.get("interval") in (None, "per-year-salary")
        return enrich(JobPosting(
            source=Platform.LEVER,
            source_job_id=p["id"],
            title=p.get("text") or "",
            company_name=company_name or site,
            location=join_locations(cats.get("location"), *(cats.get("allLocations") or [])),
            work_mode=_WORK_MODES.get((p.get("workplaceType") or "").lower()),
            description=description,
            job_url=p.get("hostedUrl") or f"https://jobs.lever.co/{site}/{p['id']}",
            apply_url=p.get("applyUrl"),
            posted_at=parse_datetime(p.get("createdAt")),
            salary_min=to_decimal(salary.get("min")) if yearly else None,
            salary_max=to_decimal(salary.get("max")) if yearly else None,
            salary_currency=(salary.get("currency") or None) if yearly else None,
            raw={"team": cats.get("team"), "department": cats.get("department"),
                 "commitment": cats.get("commitment"), "country": p.get("country")},
        ))
