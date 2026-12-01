from sqlalchemy import func, select

from app.models import JobIdentity
from app.models.enums import IdentityMatch, Platform
from app.services.dedup_service import same_role
from app.utils.normalize import role_signature
from tests.factories import DESC, ingest

L, N, I, G = Platform.LINKEDIN, Platform.NAUKRI, Platform.INDEED, Platform.GREENHOUSE


def identities(db):
    return db.scalar(select(func.count()).select_from(JobIdentity))

# ------------------------------------------------------------ same_role (pure)


def sig(company="ABC Company", title="Python Developer", location="Noida"):
    return role_signature(company, title, location)


def test_same_role_identical():
    assert same_role(sig(), sig(company="ABC Company Pvt Ltd")).same


def test_same_role_rejects_other_company():
    assert not same_role(sig(), sig(company="XYZ Corp")).same


def test_same_role_rejects_different_seniority():
    d = same_role(sig(), sig(title="Senior Python Developer"))
    assert not d.same and d.reason == "different seniority"


def test_same_role_rejects_different_level_number():
    assert not same_role(sig(title="Software Engineer II"), sig(title="Software Engineer III")).same


def test_same_role_rejects_different_city():
    assert not same_role(sig(), sig(location="Bengaluru")).same


def test_same_role_borderline_title_needs_description():
    a, b = sig(title="Python Backend Developer"), sig(title="Backend Engineer")
    assert not same_role(a, b).same                                  # no description
    assert same_role(a, b, desc_similarity=lambda: 0.9).same         # similar description
    assert not same_role(a, b, desc_similarity=lambda: 0.3).same     # different description

# ------------------------------------------------------------ ingest (DB)


def test_cross_platform_postings_share_one_identity(db, user):
    """LinkedIn, Naukri and Indeed versions of the same opening -> ONE identity."""
    li = ingest(db, user, source=L, company="ABC Company Pvt. Ltd.",
                location="Noida, Uttar Pradesh, India")
    nk = ingest(db, user, source=N, company="ABC Company", title="Python Developer - Noida")
    ind = ingest(db, user, source=I, company="abc company", title="Python Dev", location="Noida")

    assert li.identity_match == IdentityMatch.NEW and not li.is_duplicate
    assert nk.identity_match == IdentityMatch.EXACT and nk.is_duplicate
    assert ind.identity_match == IdentityMatch.EXACT and ind.is_duplicate
    assert li.job.job_identity_id == nk.job.job_identity_id == ind.job.job_identity_id
    assert nk.job.duplicate_of_job_id == li.job.id
    assert identities(db) == 1


def test_same_canonical_url_is_same_identity(db, user):
    a = ingest(db, user, source=G, title="Python Developer",
               url="https://jobs.example.com/acme/123?utm_source=li")
    b = ingest(db, user, source=Platform.ADZUNA, title="Backend Engineer, Platform",
               url="https://www.jobs.example.com/acme/123/")
    assert b.identity_match == IdentityMatch.URL
    assert a.job.job_identity_id == b.job.job_identity_id


def test_fuzzy_title_with_same_description_is_same_identity(db, user):
    a = ingest(db, user, source=G, title="Python Backend Developer")
    b = ingest(db, user, source=N, title="Backend Engineer")
    assert b.identity_match == IdentityMatch.FUZZY
    assert a.job.job_identity_id == b.job.job_identity_id


def test_developer_and_engineer_are_same_title(db, user):
    a = ingest(db, user, source=G, title="Python Backend Developer")
    b = ingest(db, user, source=N, title="Backend Python Engineer")
    assert b.identity_match in (IdentityMatch.EXACT, IdentityMatch.FUZZY)
    assert a.job.job_identity_id == b.job.job_identity_id


def test_typo_level_title_difference_is_fuzzy_match(db, user):
    a = ingest(db, user, source=G, title="Python Developer")
    b = ingest(db, user, source=N, title="Pyhton Developer", description=None)
    assert b.identity_match == IdentityMatch.FUZZY
    assert a.job.job_identity_id == b.job.job_identity_id


def test_different_roles_stay_separate(db, user):
    ingest(db, user, title="Python Developer")
    ingest(db, user, title="Senior Python Developer")
    ingest(db, user, title="Python Developer", location="Bengaluru")
    ingest(db, user, title="Python Developer", company="XYZ Corp")
    ingest(db, user, title="Data Analyst", description="Excel and Tableau dashboards " * 10)
    assert identities(db) == 5


def test_reingesting_same_posting_updates_not_duplicates(db, user):
    first = ingest(db, user, source=G, source_job_id="gh-1", title="Python Developer")
    again = ingest(db, user, source=G, source_job_id="gh-1", title="Python Developer (Updated)",
                   description=DESC + " Updated.")
    assert not again.created and again.job.id == first.job.id
    assert again.job.title == "Python Developer (Updated)"
    assert identities(db) == 1


def test_identities_are_per_user(db, user, other_user):
    a = ingest(db, user)
    b = ingest(db, other_user)
    assert a.job.job_identity_id != b.job.job_identity_id
    assert b.identity_match == IdentityMatch.NEW
