"""Adzuna job search API (free key: https://developer.adzuna.com).

GET https://api.adzuna.com/v1/api/jobs/{country}/search/{page}
    ?app_id&app_key&what&where&results_per_page&max_days_old&content-type=application/json

Notes from Adzuna's docs/terms:
- Descriptions are only a snippet, and links go via Adzuna (redirect_url).
- Free tier is "intended for evaluating the API"; limits are shown in your
  Adzuna account. Keep queries x pages small.
- Displayed listings must be labelled "Adzuna", linked to Adzuna (dashboard, Phase F).
"""
from app.config.settings import settings
from app.integrations.base import HttpClient, SourceConfigError, SourceError
from app.integrations.common import enrich, parse_datetime, to_decimal
from app.models.enums import Platform
from app.services.job_service import JobPosting
from app.utils.html_text import html_to_text

API = "https://api.adzuna.com/v1/api/jobs/{country}/search/{page}"
CURRENCY = {"in": "INR", "gb": "GBP", "us": "USD", "ca": "CAD", "au": "AUD",
            "de": "EUR", "fr": "EUR", "nl": "EUR", "sg": "SGD"}


class AdzunaAdapter:
    platform = Platform.ADZUNA
    full_snapshot = False

    def fetch(self, http: HttpClient, identifier, config, company_name):
        """config: {"country", "queries": [{"what", "where"}], "results_per_page",
        "max_pages", "max_days_old"}. `queries` is filled in by the sync service
        (from the source config, or your profile's roles x locations)."""
        if not settings.ADZUNA_APP_ID or not settings.ADZUNA_APP_KEY:
            raise SourceConfigError("ADZUNA_APP_ID / ADZUNA_APP_KEY are not set in .env")
        country = config.get("country", "in")
        queries = config.get("queries") or []
        if not queries:
            raise SourceConfigError("No Adzuna queries (set 'what' or add target roles)")

        found: dict[str, JobPosting] = {}
        for q in queries:
            for page in range(1, int(config.get("max_pages", 1)) + 1):
                params = {
                    "app_id": settings.ADZUNA_APP_ID, "app_key": settings.ADZUNA_APP_KEY,
                    "results_per_page": int(config.get("results_per_page", 50)),
                    "max_days_old": int(config.get("max_days_old", 3)),
                    "what": q["what"], "sort_by": "date",
                    "content-type": "application/json",
                }
                if q.get("where"):
                    params["where"] = q["where"]
                data = http.get_json(API.format(country=country, page=page), params)
                if not isinstance(data, dict) or not isinstance(data.get("results"), list):
                    raise SourceError("Unexpected Adzuna response shape")
                for r in data["results"]:
                    p = self._parse(r, country)
                    if p:
                        found.setdefault(p.source_job_id, p)  # same job across queries
                if len(data["results"]) < params["results_per_page"]:
                    break
        return list(found.values())

    @staticmethod
    def _parse(r: dict, country: str) -> JobPosting | None:
        company = (r.get("company") or {}).get("display_name")
        title = html_to_text(r.get("title"))
        if not company or not title or not r.get("redirect_url"):
            return None
        predicted = str(r.get("salary_is_predicted", "0")) == "1"
        return enrich(JobPosting(
            source=Platform.ADZUNA,
            source_job_id=str(r["id"]),
            title=title,
            company_name=company,
            location=(r.get("location") or {}).get("display_name"),
            description=html_to_text(r.get("description")),
            job_url=r["redirect_url"],
            posted_at=parse_datetime(r.get("created")),
            salary_min=None if predicted else to_decimal(r.get("salary_min")),
            salary_max=None if predicted else to_decimal(r.get("salary_max")),
            salary_currency=None if predicted else CURRENCY.get(country),
            salary_text="Adzuna estimate" if predicted else None,
            raw={"category": (r.get("category") or {}).get("label"),
                 "contract_time": r.get("contract_time"),
                 "contract_type": r.get("contract_type"),
                 "area": (r.get("location") or {}).get("area")},
        ))
