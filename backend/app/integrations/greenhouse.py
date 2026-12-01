"""Greenhouse public Job Board API (no key needed).

GET https://boards-api.greenhouse.io/v1/boards/{board_token}/jobs?content=true
Returns the board's full list in one response: {"jobs": [...], "meta": {"total": N}}.
"""
from app.integrations.base import HttpClient, SourceError
from app.integrations.common import enrich, parse_datetime
from app.models.enums import Platform
from app.services.job_service import JobPosting
from app.utils.html_text import html_to_text

API = "https://boards-api.greenhouse.io/v1/boards/{token}/jobs"


class GreenhouseAdapter:
    platform = Platform.GREENHOUSE
    full_snapshot = True

    def fetch(self, http: HttpClient, identifier, config, company_name):
        data = http.get_json(API.format(token=identifier), {"content": "true"})
        if not isinstance(data, dict) or not isinstance(data.get("jobs"), list):
            raise SourceError("Unexpected Greenhouse response shape")
        return [self._parse(j, identifier, company_name) for j in data["jobs"]]

    @staticmethod
    def _parse(j: dict, token: str, company_name: str | None) -> JobPosting:
        url = j.get("absolute_url") or f"https://boards.greenhouse.io/{token}/jobs/{j['id']}"
        return enrich(JobPosting(
            source=Platform.GREENHOUSE,
            source_job_id=str(j["id"]),
            title=j.get("title") or "",
            company_name=j.get("company_name") or company_name or token,
            location=(j.get("location") or {}).get("name"),
            description=html_to_text(j.get("content"), escaped=True),
            job_url=url,
            apply_url=url,
            posted_at=parse_datetime(j.get("first_published") or j.get("updated_at")),
            raw={
                "updated_at": j.get("updated_at"),
                "departments": [d.get("name") for d in j.get("departments") or []],
                "offices": [o.get("name") for o in j.get("offices") or []],
            },
        ))
