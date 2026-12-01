import threading
from concurrent.futures import ThreadPoolExecutor

import pytest
from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError

from app.models import Application, ApplicationEvent, Job, JobIdentity
from app.models.enums import ApplicationStatus as S, IdentityMatch, Platform
from app.services import application_service as svc
from tests.factories import ingest

L, N, I, G = Platform.LINKEDIN, Platform.NAUKRI, Platform.INDEED, Platform.GREENHOUSE


def app_count(db):
    return db.scalar(select(func.count()).select_from(Application))

# ------------------------------------------------------------ the core promise


def test_applied_on_linkedin_skips_naukri_and_indeed(db, user):
    """Your example: applied via LinkedIn -> Naukri and Indeed postings are skipped."""
    li = ingest(db, user, source=L, company="ABC Company Pvt Ltd", title="Python Developer")
    svc.mark_applied_manually(db, user.id, job_id=li.job.id, platform=L)
    db.commit()

    for source, company, title in [(N, "ABC Company", "Python Developer - Noida"),
                                   (I, "abc company", "Python Dev")]:
        r = ingest(db, user, source=source, company=company, title=title)
        assert r.already_applied, f"{source} posting should be flagged as already applied"
        result = svc.create_application(db, user.id, r.job)
        db.commit()
        assert not result.created
        assert result.application.status == S.APPLIED

    assert app_count(db) == 1


def test_manual_application_without_a_discovered_job(db, user):
    """Applied on Naukri before the system ever saw the job."""
    svc.mark_applied_manually(db, user.id, company="ABC Company", title="Python Developer",
                              location="Noida", platform=N,
                              url="https://www.naukri.com/job-listings-123?src=x")
    db.commit()
    later = ingest(db, user, source=G, company="ABC Company Pvt Ltd", title="Python Developer")
    assert later.already_applied
    assert not svc.create_application(db, user.id, later.job).created


def test_mark_applied_manually_is_idempotent(db, user):
    job = ingest(db, user).job
    a = svc.mark_applied_manually(db, user.id, job_id=job.id, platform=L)
    b = svc.mark_applied_manually(db, user.id, job_id=job.id, platform=L)
    db.commit()
    assert a.id == b.id and app_count(db) == 1


def test_manual_mark_converts_queued_application(db, user):
    job = ingest(db, user).job
    queued = svc.create_application(db, user.id, job, status=S.APPROVAL_REQUIRED).application
    applied = svc.mark_applied_manually(db, user.id, job_id=job.id, platform=L)
    db.commit()
    assert applied.id == queued.id and applied.status == S.APPLIED and applied.is_manual
    assert applied.applied_at is not None


def test_database_rejects_second_application_for_same_identity(db, user):
    job = ingest(db, user).job
    svc.create_application(db, user.id, job)
    db.commit()
    db.add(Application(user_id=user.id, job_identity_id=job.job_identity_id,
                       status=S.READY_TO_APPLY.value))
    with pytest.raises(IntegrityError, match="uq_applications_user_identity"):
        db.commit()
    db.rollback()


def test_database_requires_applied_at_for_applied(db, user):
    job = ingest(db, user).job
    db.add(Application(user_id=user.id, job_identity_id=job.job_identity_id,
                       status=S.APPLIED.value))
    with pytest.raises(IntegrityError, match="applied_at_when_submitted"):
        db.commit()
    db.rollback()


def test_fuzzy_blocker_catches_split_identities(db, user):
    """Even if two postings of one opening ended up as separate identities,
    applying to one blocks the other."""
    first = ingest(db, user, title="Python Developer").job
    svc.mark_applied_manually(db, user.id, job_id=first.id, platform=L)
    db.commit()
    # Force a split by creating a second identity + job directly (bypassing ingest's merge)
    ident = JobIdentity(user_id=user.id, identity_hash="x" * 64, normalized_company="abc",
                        company_core="abc", normalized_title="pyhton engineer",
                        location_key="noida", cities=["noida"], is_remote=False)
    db.add(ident)
    db.flush()
    second = Job(user_id=user.id, job_identity_id=ident.id, source=N.value,
                 source_job_id="split-1", title="Python Developers", company_name="ABC",
                 location="Noida", job_url="https://n.example.com/1",
                 identity_match=IdentityMatch.NEW.value)
    db.add(second)
    db.commit()

    result = svc.create_application(db, user.id, second)
    db.commit()
    assert not result.created and "matches application" in result.reason
    assert app_count(db) == 1


def test_other_users_applications_do_not_block_me(db, user, other_user):
    theirs = ingest(db, other_user).job
    svc.mark_applied_manually(db, other_user.id, job_id=theirs.id, platform=L)
    mine = ingest(db, user).job
    assert svc.create_application(db, user.id, mine).created


def test_cannot_queue_another_users_job(db, user, other_user):
    theirs = ingest(db, other_user).job
    with pytest.raises(svc.ApplicationError):
        svc.create_application(db, user.id, theirs)

# ------------------------------------------------------------ submission flow


def queued(db, user, **kw):
    job = ingest(db, user, **kw).job
    app = svc.create_application(db, user.id, job).application
    db.commit()
    return app


def test_submission_happy_path_and_idempotent_result(db, user):
    app = queued(db, user)
    key = svc.begin_submission(db, user.id, app.id)
    db.commit()
    assert key and svc.begin_submission(db, user.id, app.id) is None  # can't claim twice

    done = svc.record_submission_result(db, user.id, app.id, key, confirmed=True,
                                        applied_via=G, confirmation_ref="GH-123")
    again = svc.record_submission_result(db, user.id, app.id, key, confirmed=True)
    db.commit()
    assert done.status == again.status == S.APPLIED and done.applied_at is not None
    events = [e.to_status for e in db.scalars(select(ApplicationEvent)
              .where(ApplicationEvent.application_id == app.id).order_by(ApplicationEvent.id))]
    assert events == ["ready_to_apply", "submitting", "applied"]


def test_wrong_key_cannot_record_result(db, user):
    app = queued(db, user)
    svc.begin_submission(db, user.id, app.id)
    db.commit()
    with pytest.raises(svc.ConcurrentUpdate):
        svc.record_submission_result(db, user.id, app.id, "not-the-key", confirmed=True)


def test_unknown_outcome_stays_submitting_and_blocks(db, user):
    app = queued(db, user)
    svc.begin_submission(db, user.id, app.id)
    db.commit()
    # crash: no result recorded
    dup = ingest(db, user, source=N)
    assert dup.already_applied
    assert not svc.create_application(db, user.id, dup.job).created
    assert db.get(Application, app.id, populate_existing=True).status == S.SUBMITTING


def test_approval_required_cannot_be_submitted_until_approved(db, user):
    job = ingest(db, user).job
    app = svc.create_application(db, user.id, job, status=S.APPROVAL_REQUIRED).application
    db.commit()
    assert svc.begin_submission(db, user.id, app.id) is None
    svc.transition(db, user.id, app.id, S.READY_TO_APPLY, actor="user")
    db.commit()
    assert svc.begin_submission(db, user.id, app.id)


def test_begin_submission_skips_if_matching_opening_applied_meanwhile(db, user):
    app = queued(db, user, title="Python Developer")
    # Split identity applied manually in the meantime
    ident = JobIdentity(user_id=user.id, identity_hash="y" * 64, normalized_company="abc",
                        company_core="abc", normalized_title="pyhton engineer",
                        location_key="noida", cities=["noida"], is_remote=False)
    db.add(ident)
    db.flush()
    db.add(Application(user_id=user.id, job_identity_id=ident.id, status=S.APPLIED.value,
                       applied_at=func.now(), is_manual=True))
    db.commit()
    assert svc.begin_submission(db, user.id, app.id) is None
    db.commit()
    assert db.get(Application, app.id, populate_existing=True).status == S.SKIPPED


def test_invalid_transitions_rejected(db, user):
    app = queued(db, user)
    with pytest.raises(svc.InvalidTransition):
        svc.transition(db, user.id, app.id, S.INTERVIEW, actor="user")
    svc.transition(db, user.id, app.id, S.APPLIED, actor="user")
    db.commit()
    with pytest.raises(svc.InvalidTransition):   # can't un-apply
        svc.transition(db, user.id, app.id, S.READY_TO_APPLY, actor="user")


def test_system_cannot_resolve_submitting_by_plain_transition(db, user):
    app = queued(db, user)
    svc.begin_submission(db, user.id, app.id)
    db.commit()
    with pytest.raises(svc.InvalidTransition):
        svc.transition(db, user.id, app.id, S.FAILED, actor="system")
    # but you can, after checking the site yourself
    assert svc.transition(db, user.id, app.id, S.APPLIED, actor="user").status == S.APPLIED

# ------------------------------------------------------------ concurrency


def _run_parallel(n, fn):
    barrier = threading.Barrier(n)

    def wrapped(i):
        barrier.wait()
        return fn(i)

    with ThreadPoolExecutor(n) as pool:
        return list(pool.map(wrapped, range(n)))


def test_parallel_runs_create_exactly_one_application(db, user, SessionTest):
    """8 runs try to queue the same opening (found on different platforms) at once."""
    jobs = [ingest(db, user, source=src).job.id for src in (L, N, I, G) * 2]

    def attempt(i):
        with SessionTest() as s:
            r = svc.create_application(s, user.id, s.get(Job, jobs[i]))
            s.commit()
            return r.created

    results = _run_parallel(8, attempt)
    assert results.count(True) == 1
    assert app_count(db) == 1


def test_parallel_runs_split_identities_still_one_application(db, user, SessionTest):
    """Race on two *different* identities of the same opening: the advisory lock
    + fuzzy check must still allow only one."""
    a = ingest(db, user, title="Python Developer").job
    ident = JobIdentity(user_id=user.id, identity_hash="z" * 64, normalized_company="abc",
                        company_core="abc", normalized_title="pyhton engineer",
                        location_key="noida", cities=["noida"], is_remote=False)
    db.add(ident)
    db.flush()
    b = Job(user_id=user.id, job_identity_id=ident.id, source=N.value, source_job_id="race-b",
            title="Python Developers", company_name="ABC", location="Noida",
            job_url="https://n.example.com/b", identity_match=IdentityMatch.NEW.value)
    db.add(b)
    db.commit()
    job_ids = [a.id, b.id] * 4

    def attempt(i):
        with SessionTest() as s:
            app = svc.create_application(s, user.id, s.get(Job, job_ids[i])).application
            s.commit()
            key = svc.begin_submission(s, user.id, app.id)
            s.commit()
            return key

    keys = [k for k in _run_parallel(8, attempt) if k]
    assert app_count(db) == 1
    assert len(keys) == 1


def test_parallel_submission_claims_only_once(db, user, SessionTest):
    app = queued(db, user)

    def attempt(i):
        with SessionTest() as s:
            key = svc.begin_submission(s, user.id, app.id)
            s.commit()
            return key

    keys = [k for k in _run_parallel(8, attempt) if k]
    assert len(keys) == 1
