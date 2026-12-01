"""Synthetic API payloads shaped exactly like the real Greenhouse / Lever /
Ashby / Adzuna responses (verified against live boards), plus a fake transport."""
import html
import json

import httpx

from tests.factories import DESC


def gh_job(id, title="Python Developer", location="Noida, Uttar Pradesh, India",
           company="ABC Company", content=None):
    body = content or f"<div><p>{DESC}</p><ul><li>2-4 years of experience</li></ul></div>"
    return {
        "id": id, "title": title, "company_name": company,
        "absolute_url": f"https://boards.greenhouse.io/abc/jobs/{id}?gh_jid={id}",
        "location": {"name": location}, "content": html.escape(body),
        "first_published": "2026-11-10T04:49:33-05:00", "updated_at": "2026-11-11T07:32:56-05:00",
        "departments": [{"id": 1, "name": "Engineering"}], "offices": [{"id": 2, "name": location}],
        "internal_job_id": 1, "metadata": [], "requisition_id": "R1", "language": "en",
    }


def lever_posting(id, title="Python Backend Developer", location="Noida", mode="hybrid"):
    return {
        "id": id, "text": title,
        "categories": {"location": location, "team": "Platform", "department": "Engineering",
                       "commitment": "Permanent", "allLocations": [location]},
        "descriptionPlain": DESC, "description": f"<div>{DESC}</div>",
        "lists": [{"text": "Requirements", "content": "<li>3+ years Python</li><li>FastAPI</li>"}],
        "additionalPlain": "Compensation: 12-18 LPA", "workplaceType": mode,
        "hostedUrl": f"https://jobs.lever.co/acme/{id}",
        "applyUrl": f"https://jobs.lever.co/acme/{id}/apply",
        "createdAt": 1792767640768, "country": "IN",
    }


def ashby_job(id, title="Generative AI Engineer", listed=True, salary=True):
    job = {
        "id": id, "title": title, "department": "AI", "team": "Applied AI",
        "employmentType": "FullTime", "location": "Noida",
        "secondaryLocations": [{"location": "Remote - India", "address": {}}],
        "publishedAt": "2026-11-05T02:20:02.702+00:00", "isListed": listed, "isRemote": False,
        "workplaceType": "Hybrid", "jobUrl": f"https://jobs.ashbyhq.com/acme/{id}",
        "applyUrl": f"https://jobs.ashbyhq.com/acme/{id}/application",
        "descriptionHtml": f"<p>{DESC}</p>", "descriptionPlain": DESC,
    }
    if salary:
        job["compensation"] = {
            "compensationTierSummary": "₹15L – ₹25L",
            "summaryComponents": [{"compensationType": "Salary", "interval": "1 YEAR",
                                   "currencyCode": "INR", "minValue": 1500000, "maxValue": 2500000}],
        }
    return job


def adzuna_result(id, title="<strong>Python</strong> Developer", company="ABC Company",
                  predicted="0"):
    return {
        "__CLASS__": "Adzuna::API::Response::Job", "id": str(id), "title": title,
        "company": {"display_name": company},
        "location": {"display_name": "Noida, Uttar Pradesh", "area": ["India", "Uttar Pradesh", "Noida"]},
        "description": DESC[:400] + "...", "redirect_url": f"https://www.adzuna.in/land/ad/{id}?se=x",
        "created": "2026-11-27T10:00:00Z", "salary_min": 800000, "salary_max": 1200000,
        "salary_is_predicted": predicted, "contract_time": "full_time",
        "category": {"label": "IT Jobs", "tag": "it-jobs"},
    }


class FakeAPI:
    """Route table: (host, path-prefix) -> list of responses (last one repeats)."""

    def __init__(self):
        self.routes: dict[tuple[str, str], list] = {}
        self.calls: list[httpx.Request] = []

    def add(self, host, path, *responses):
        self.routes[(host, path)] = list(responses)
        return self

    def __call__(self, request: httpx.Request) -> httpx.Response:
        self.calls.append(request)
        for (host, path), responses in self.routes.items():
            if request.url.host == host and request.url.path.startswith(path):
                r = responses.pop(0) if len(responses) > 1 else responses[0]
                if isinstance(r, httpx.Response):
                    return r
                if callable(r):
                    return r(request)
                if isinstance(r, int):
                    return httpx.Response(r, text="error")
                if isinstance(r, str):
                    return httpx.Response(200, text=r, headers={"content-type": "text/html"})
                return httpx.Response(200, content=json.dumps(r),
                                      headers={"content-type": "application/json"})
        return httpx.Response(404, text="no route")

    def client(self):
        from app.integrations import HttpClient
        return HttpClient(httpx.MockTransport(self), sleep=lambda s: None)


GH = "boards-api.greenhouse.io"
LEVER = "api.lever.co"
ASHBY = "api.ashbyhq.com"
ADZUNA = "api.adzuna.com"
