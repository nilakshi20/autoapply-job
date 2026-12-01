import time

import pytest
from sqlalchemy import func, select

from app.config.settings import settings
from app.models import Job, JobIdentity, JobSource
from app.models.enums import JobStatus, Platform
from app.services import application_service as apps
from app.services import company_service as cs
from app.services.sync_service import adzuna_queries, sync_all, sync_source
from tests.fake_sources import (ADZUNA, ASHBY, GH, FakeAPI, adzuna_result, ashby_job,
                                gh_job)


def gh_source(db, user, token="abc", name="ABC Company"):
    company = cs.create_company(db, user.id, name=name)
    s = cs.add_source(db, user.id, platform="greenhouse", identifier=token, company_id=company.id)
    db.commit()
    return s


def jobs(db, **filters):
    return list(db.scalars(select(Job).filter_by(**filters).order_by(Job.id)))


def test_sync_creates_jobs_and_records_success(db, user):
    src = gh_source(db, user)
    api = FakeAPI().add(GH, "/v1/boards/abc/jobs", {"jobs": [gh_job(1), gh_job(2, "ML Engineer")]})
    with api.client() as http:
        r = sync_source(db, src, http)
    assert r.ok and (r.fetched, r.created, r.updated) == (2, 2, 0)
    db.refresh(src)
    assert src.last_success_at and src.last_error is None and src.consecutive_failures == 0
    job = jobs(db)[0]
    assert job.job_source_id == src.id and job.company_id == src.company_id
    assert job.source == "greenhouse" and job.source_job_id == "1"


def test_resync_updates_and_closes_removed_postings(db, user):
    src = gh_source(db, user)
    api = FakeAPI().add(GH, "/v1/boards/abc/jobs",
                        {"jobs": [gh_job(1), gh_job(2, "ML Engineer")]},
                        {"jobs": [gh_job(1, "Python Developer II")]},
                        {"jobs": [gh_job(1, "Python Developer II"), gh_job(2, "ML Engineer")]})
    with api.client() as http:
        sync_source(db, src, http)
        r2 = sync_source(db, src, http)
        assert (r2.updated, r2.created, r2.closed) == (1, 0, 1)
        statuses = {j.source_job_id: j.status for j in jobs(db)}
        assert statuses == {"1": JobStatus.DISCOVERED, "2": JobStatus.CLOSED}
        r3 = sync_source(db, src, http)                      # job 2 is back
    assert r3.closed == 0
    assert {j.source_job_id: j.status for j in jobs(db)}["2"] == JobStatus.DISCOVERED


def test_failed_source_recorded_and_others_continue(db, user):
    bad = gh_source(db, user, token="gone", name="Gone Inc")
    good = gh_source(db, user, token="abc")
    api = (FakeAPI().add(GH, "/v1/boards/gone/jobs", 404)
           .add(GH, "/v1/boards/abc/jobs", {"jobs": [gh_job(1)]}))
    with api.client() as http:
        results = sync_all(db, user.id, http)
    assert [r.ok for r in results] == [False, True]
    db.refresh(bad)
    assert "404" in bad.last_error and bad.consecutive_failures == 1 and bad.last_success_at is None
    assert len(jobs(db, job_source_id=good.id)) == 1


def test_bad_posting_skipped_not_fatal(db, user):
    src = gh_source(db, user)
    api = FakeAPI().add(GH, "/v1/boards/abc/jobs", {"jobs": [gh_job(1, title="  "), gh_job(2)]})
    with api.client() as http:
        r = sync_source(db, src, http)
    assert r.ok and r.skipped == 1 and r.created == 1


def test_disabled_sources_and_companies_skipped(db, user):
    off_source = gh_source(db, user, token="off1", name="Off One")
    cs.update_source(db, user.id, off_source.id, enabled=False)
    off_company = gh_source(db, user, token="off2", name="Off Two")
    cs.update_company(db, user.id, off_company.company_id, enabled=False)
    on = gh_source(db, user, token="abc")
    db.commit()
    api = FakeAPI().add(GH, "/v1/boards/abc/jobs", {"jobs": []})
    with api.client() as http:
        results = sync_all(db, user.id, http)
    assert [r.source_id for r in results] == [on.id]


def test_cross_platform_duplicate_detected_during_sync(db, user, monkeypatch):
    """ABC's own Greenhouse posting and the same job via Adzuna -> one identity,
    and if you applied to one, the other is flagged."""
    monkeypatch.setattr(settings, "ADZUNA_APP_ID", "id")
    monkeypatch.setattr(settings, "ADZUNA_APP_KEY", "key")
    gh = gh_source(db, user)
    az = cs.add_source(db, user.id, platform="adzuna", identifier="search",
                       config={"what": "python developer", "where": "Noida"})
    db.commit()
    api = (FakeAPI().add(GH, "/v1/boards/abc/jobs", {"jobs": [gh_job(1)]})
           .add(ADZUNA, "/v1/api/jobs/in/search/", {"results": [adzuna_result(77)]}))
    with api.client() as http:
        sync_source(db, gh, http)
        apps.mark_applied_manually(db, user.id, job_id=jobs(db)[0].id, platform=Platform.GREENHOUSE)
        db.commit()
        r = sync_source(db, az, http)
    assert r.created == 1 and r.duplicates == 1 and r.already_applied == 1
    assert db.scalar(select(func.count()).select_from(JobIdentity)) == 1


def test_adzuna_queries_come_from_profile(db, user):
    s = cs.add_source(db, user.id, platform="adzuna", identifier="profile")
    db.commit()
    queries = adzuna_queries(db, s)
    assert {"what": "Python Developer", "where": "Noida"} in queries
    assert {"what": "AI/ML Engineer", "where": "Delhi NCR"} in queries
    assert len(queries) == 10   # 5 roles x 2 locations


def test_adzuna_without_keys_fails_cleanly(db, user, monkeypatch):
    monkeypatch.setattr(settings, "ADZUNA_APP_ID", None)
    s = cs.add_source(db, user.id, platform="adzuna", identifier="profile")
    db.commit()
    with FakeAPI().client() as http:
        r = sync_source(db, s, http)
    assert not r.ok and "ADZUNA_APP_ID" in r.error


def test_large_board_syncs_quickly(db, user):
    """A 400-job board (OpenAI-sized boards have ~900) must not be quadratic."""
    company = cs.create_company(db, user.id, name="Big Co")
    src = cs.add_source(db, user.id, platform="ashby", identifier="big", company_id=company.id)
    db.commit()
    titles = ["Software Engineer, {}", "Research Engineer, {}", "Product Manager, {}",
              "Data Scientist, {}"]
    board = [ashby_job(f"j{i}", titles[i % 4].format(f"Team {i // 4}")) for i in range(400)]
    api = FakeAPI().add(ASHBY, "/posting-api/job-board/big", {"jobs": board})
    t = time.monotonic()
    with api.client() as http:
        r = sync_source(db, src, http)
    elapsed = time.monotonic() - t
    assert r.ok and r.created == 400
    assert elapsed < 30, f"took {elapsed:.1f}s"

# ------------------------------------------------------------ source validation


@pytest.mark.parametrize("kwargs,message", [
    (dict(platform="linkedin", identifier="x"), "no authorized job API"),
    (dict(platform="greenhouse", identifier="x"), "must belong to a company"),
    (dict(platform="adzuna", identifier="bad id!"), "Identifier may only"),
    (dict(platform="adzuna", identifier="s", config={"max_pages": 99}), "Invalid adzuna config"),
    (dict(platform="myspace", identifier="x"), "Unknown platform"),
])
def test_invalid_sources_rejected(db, user, kwargs, message):
    with pytest.raises(ValueError, match=message):
        cs.add_source(db, user.id, **kwargs)


def test_duplicate_source_rejected(db, user):
    gh_source(db, user)
    company2 = cs.create_company(db, user.id, name="ABC Duplicate Board")
    with pytest.raises(cs.Conflict):
        cs.add_source(db, user.id, platform="greenhouse", identifier="abc", company_id=company2.id)
