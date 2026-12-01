from decimal import Decimal

import httpx
import pytest

from app.config.settings import settings
from app.integrations import ADAPTERS, SourceConfigError, SourceError, SourceNotFound
from app.models.enums import Platform
from tests.fake_sources import (ADZUNA, ASHBY, GH, LEVER, FakeAPI, adzuna_result,
                                ashby_job, gh_job, lever_posting)


def fetch(api, platform, identifier="abc", config=None, company="ABC Company"):
    with api.client() as http:
        return ADAPTERS[platform].fetch(http, identifier, config or {}, company)

# ------------------------------------------------------------ greenhouse


def test_greenhouse_parses_board():
    api = FakeAPI().add(GH, "/v1/boards/abc/jobs", {"jobs": [gh_job(1), gh_job(2, "Senior ML Engineer")],
                                                     "meta": {"total": 2}})
    jobs = fetch(api, Platform.GREENHOUSE)
    assert [j.source_job_id for j in jobs] == ["1", "2"]
    j = jobs[0]
    assert j.title == "Python Developer" and j.company_name == "ABC Company"
    assert j.location == "Noida, Uttar Pradesh, India"
    assert "&lt;" not in j.description and "<p>" not in j.description  # unescaped + stripped
    assert "FastAPI" in j.description
    assert (j.experience_min_years, j.experience_max_years) == (Decimal(2), Decimal(3))
    assert j.posted_at.year == 2026
    assert api.calls[0].url.params["content"] == "true"


def test_greenhouse_404_is_not_found():
    api = FakeAPI().add(GH, "/v1/boards/", httpx.Response(404, json={"status": 404, "error": "Job not found"}))
    with pytest.raises(SourceNotFound):
        fetch(api, Platform.GREENHOUSE, "nope")


def test_greenhouse_bad_shape():
    api = FakeAPI().add(GH, "/v1/boards/", {"unexpected": True})
    with pytest.raises(SourceError, match="Unexpected Greenhouse"):
        fetch(api, Platform.GREENHOUSE)

# ------------------------------------------------------------ lever


def test_lever_parses_and_paginates():
    page1 = [lever_posting(f"id-{i}") for i in range(100)]
    page2 = [lever_posting("id-100", title="Agentic AI Developer", mode="remote")]
    api = FakeAPI().add(LEVER, "/v0/postings/acme", page1, page2)
    jobs = fetch(api, Platform.LEVER, "acme", company="Acme")
    assert len(jobs) == 101 and len(api.calls) == 2
    assert api.calls[1].url.params["skip"] == "100"
    j = jobs[0]
    assert j.work_mode == "hybrid" and j.company_name == "Acme"
    assert "Requirements" in j.description and "3+ years Python" in j.description
    assert j.apply_url.endswith("/apply")
    assert (j.salary_min, j.salary_max, j.salary_currency) == (Decimal(1_200_000), Decimal(1_800_000), "INR")
    assert jobs[-1].work_mode == "remote"


def test_lever_eu_region():
    api = FakeAPI().add("api.eu.lever.co", "/v0/postings/acme", [lever_posting("x")])
    assert len(fetch(api, Platform.LEVER, "acme", {"region": "eu"})) == 1

# ------------------------------------------------------------ ashby


def test_ashby_parses_and_skips_unlisted():
    api = FakeAPI().add(ASHBY, "/posting-api/job-board/acme",
                        {"apiVersion": "1", "jobs": [ashby_job("a"), ashby_job("b", listed=False)]})
    jobs = fetch(api, Platform.ASHBY, "acme")
    assert [j.source_job_id for j in jobs] == ["a"]
    j = jobs[0]
    assert j.location == "Noida / Remote - India" and j.work_mode == "hybrid"
    assert (j.salary_min, j.salary_max, j.salary_currency) == (Decimal(1_500_000), Decimal(2_500_000), "INR")
    assert api.calls[0].url.params["includeCompensation"] == "true"

# ------------------------------------------------------------ adzuna


@pytest.fixture
def adzuna_keys(monkeypatch):
    monkeypatch.setattr(settings, "ADZUNA_APP_ID", "test-id")
    monkeypatch.setattr(settings, "ADZUNA_APP_KEY", "test-key")


def test_adzuna_requires_keys(monkeypatch):
    monkeypatch.setattr(settings, "ADZUNA_APP_ID", None)
    with pytest.raises(SourceConfigError, match="ADZUNA_APP_ID"):
        fetch(FakeAPI(), Platform.ADZUNA, "s", {"queries": [{"what": "python"}]})


def test_adzuna_parses_queries_and_dedupes(adzuna_keys):
    api = FakeAPI().add(ADZUNA, "/v1/api/jobs/in/search/",
                        {"results": [adzuna_result(1), adzuna_result(2, predicted="1")]},
                        {"results": [adzuna_result(1), adzuna_result(3, title="ML Engineer")]})
    jobs = fetch(api, Platform.ADZUNA, "s", {"country": "in", "results_per_page": 50, "queries": [
        {"what": "Python Developer", "where": "Noida"}, {"what": "ML Engineer", "where": "Noida"}]})
    assert sorted(j.source_job_id for j in jobs) == ["1", "2", "3"]  # job 1 appeared twice
    j1 = next(j for j in jobs if j.source_job_id == "1")
    assert j1.title == "Python Developer"                            # <strong> stripped
    assert j1.salary_currency == "INR" and j1.salary_min == Decimal(800000)
    j2 = next(j for j in jobs if j.source_job_id == "2")
    assert j2.salary_min is None and j2.salary_text == "Adzuna estimate"   # predicted salary dropped
    params = api.calls[0].url.params
    assert params["what"] == "Python Developer" and params["where"] == "Noida"
    assert params["app_id"] == "test-id"


def test_adzuna_key_never_in_error_message(adzuna_keys):
    api = FakeAPI().add(ADZUNA, "/v1/api/", 401)
    with pytest.raises(SourceError) as e:
        fetch(api, Platform.ADZUNA, "s", {"queries": [{"what": "python"}]})
    assert "test-key" not in str(e.value) and "HTTP 401" in str(e.value)

# ------------------------------------------------------------ retries


def test_retries_then_succeeds():
    api = FakeAPI().add(GH, "/v1/boards/abc/jobs",
                        httpx.Response(429, headers={"Retry-After": "2"}), 503,
                        {"jobs": [gh_job(1)], "meta": {}})
    assert len(fetch(api, Platform.GREENHOUSE)) == 1
    assert len(api.calls) == 3


def test_gives_up_after_three_attempts():
    api = FakeAPI().add(GH, "/v1/boards/abc/jobs", 500)
    with pytest.raises(SourceError, match="after 3 attempts"):
        fetch(api, Platform.GREENHOUSE)
    assert len(api.calls) == 3


def test_network_errors_are_retried():
    attempts = []

    def flaky(request):
        attempts.append(1)
        if len(attempts) < 2:
            raise httpx.ConnectError("boom")
        return httpx.Response(200, json={"jobs": [], "meta": {}})

    api = FakeAPI().add(GH, "/v1/boards/abc/jobs", flaky)
    assert fetch(api, Platform.GREENHOUSE) == [] and len(attempts) == 2


def test_other_4xx_not_retried():
    api = FakeAPI().add(GH, "/v1/boards/abc/jobs", 403)
    with pytest.raises(SourceError, match="HTTP 403"):
        fetch(api, Platform.GREENHOUSE)
    assert len(api.calls) == 1
