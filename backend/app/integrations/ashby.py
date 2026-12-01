"""Ashby public Job Posting API (no key needed).

GET https://api.ashbyhq.com/posting-api/job-board/{job_board_name}?includeCompensation=true
Returns the full board: {"apiVersion": "1", "jobs": [...]}.
"""
from app.integrations.base import HttpClient, SourceError
from app.integrations.common import enrich, join_locations, parse_datetime, to_decimal
from app.models.enums import Platform
from app.services.job_service import JobPosting
from app.utils.html_text import html_to_text

API = "https://api.ashbyhq.com/posting-api/job-board/{name}"
_WORK_MODES = {"remote": "remote", "hybrid": "hybrid", "onsite": "onsite"}


class AshbyAdapter:
    platform = Platform.ASHBY
    full_snapshot = True

    def fetch(self, http: HttpClient, identifier, config, company_name):
        data = http.get_json(API.format(name=identifier), {"includeCompensation": "true"})
        if not isinstance(data, dict) or not isinstance(data.get("jobs"), list):
            raise SourceError("Unexpected Ashby response shape")
        return [self._parse(j, identifier, company_name)
                for j in data["jobs"] if j.get("isListed", True)]

    @staticmethod
    def _parse(j: dict, name: str, company_name: str | None) -> JobPosting:
        work_mode = _WORK_MODES.get((j.get("workplaceType") or "").lower())
        if work_mode is None and j.get("isRemote"):
            work_mode = "remote"

        lo = hi = currency = None
        comp = j.get("compensation") or {}
        for c in comp.get("summaryComponents") or []:
            if c.get("compensationType") == "Salary" and c.get("interval") == "1 YEAR":
                lo, hi = to_decimal(c.get("minValue")), to_decimal(c.get("maxValue"))
                currency = c.get("currencyCode")
                break

        url = j.get("jobUrl") or f"https://jobs.ashbyhq.com/{name}/{j['id']}"
        return enrich(JobPosting(
            source=Platform.ASHBY,
            source_job_id=j["id"],
            title=j.get("title") or "",
            company_name=company_name or name,
            location=join_locations(j.get("location"),
                                    *(s.get("location") for s in j.get("secondaryLocations") or [])),
            work_mode=work_mode,
            description=j.get("descriptionPlain") or html_to_text(j.get("descriptionHtml")),
            job_url=url,
            apply_url=j.get("applyUrl") or url,
            posted_at=parse_datetime(j.get("publishedAt")),
            salary_min=lo, salary_max=hi, salary_currency=currency,
            salary_text=comp.get("compensationTierSummary"),
            raw={"department": j.get("department"), "team": j.get("team"),
                 "employment_type": j.get("employmentType")},
        ))
