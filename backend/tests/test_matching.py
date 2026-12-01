import pytest
from sqlalchemy import func, select

from app.config.settings import settings
from app.ml.classifier import NotEnoughLabels
from app.models import Job, JobEmbedding, JobMatch, MLModel, Profile, Resume
from app.models.enums import JobStatus, MatchCategory, Platform
from app.services import matching_service as ms
from app.services import resume_service as rs
from tests.factories import ingest
from tests.ml_helpers import FakeEmbedder, make_docx, make_pdf

EMB = FakeEmbedder()
GOOD_DESC = ("We need a Python developer with 2-4 years of experience: FastAPI, SQLAlchemy, "
             "PostgreSQL, Redis, Docker, AWS, LangChain, RAG and LLMs. Build backend services.")

# ------------------------------------------------------------ resumes


def test_upload_parse_store_privately(db, user):
    r = rs.upload_resume(db, user.id, "../../etc/My CV.docx", make_docx())
    db.commit()
    assert r.is_default and r.original_filename == "My CV.docx"   # path stripped
    assert {"Python", "FastAPI", "LangChain"} <= set(r.parsed_skills)
    path = settings.STORAGE_DIR / r.storage_key
    assert path.exists() and path.read_bytes()[:2] == b"PK"
    assert str(user.id) in r.storage_key and r.sha256 in r.storage_key


def test_reupload_same_file_is_deduplicated(db, user):
    a = rs.upload_resume(db, user.id, "cv.pdf", make_pdf())
    b = rs.upload_resume(db, user.id, "cv-again.pdf", make_pdf())
    assert a.id == b.id and db.scalar(select(func.count()).select_from(Resume)) == 1


def test_default_switching_and_delete(db, user):
    a = rs.upload_resume(db, user.id, "a.pdf", make_pdf())
    b = rs.upload_resume(db, user.id, "b.docx", make_docx())
    db.commit()
    db.refresh(a)
    assert b.is_default and not a.is_default
    rs.delete_resume(db, user.id, b.id)
    db.commit()
    db.refresh(a)
    assert a.is_default                                     # falls back to remaining one
    assert not (settings.STORAGE_DIR / b.storage_key).exists()


def test_cannot_touch_other_users_resume(db, user, other_user):
    r = rs.upload_resume(db, other_user.id, "cv.pdf", make_pdf())
    db.commit()
    with pytest.raises(rs.ResumeNotFound):
        rs.delete_resume(db, user.id, r.id)

# ------------------------------------------------------------ matching


def test_match_jobs_scores_and_explains(db, user):
    good = ingest(db, user, title="Python Backend Developer", description=GOOD_DESC).job
    far = ingest(db, user, title="Python Backend Developer", location="Bengaluru",
                 company="Far Co", description=GOOD_DESC).job
    sales = ingest(db, user, title="Account Executive", company="Sales Co",
                   description="Sell our SaaS to enterprises " * 5).job
    s = ms.match_jobs(db, user.id, embedder=EMB)
    assert s.scored == 3

    def m(job):
        return db.scalar(select(JobMatch).where(JobMatch.job_id == job.id))
    assert m(good).category in (MatchCategory.EXCELLENT, MatchCategory.GOOD)
    assert m(good).location_fit == "match" and "FastAPI" in m(good).matched_skills
    assert m(far).category == MatchCategory.NOT_RELEVANT and m(far).location_fit == "other_city"
    assert m(sales).category == MatchCategory.NOT_RELEVANT
    assert db.get(Job, good.id).status == JobStatus.MATCHED
    assert db.get(Job, far.id).status == JobStatus.NOT_RELEVANT
    # The out-of-area job was never embedded (saves time on big boards)
    embedded = set(db.scalars(select(JobEmbedding.job_id)))
    assert good.id in embedded and far.id not in embedded


def test_resume_skills_count_toward_matching(db, user):
    profile = db.scalar(select(Profile).where(Profile.user_id == user.id))
    profile.skills = ["Python"]
    db.commit()
    job = ingest(db, user, description=GOOD_DESC).job
    ms.match_jobs(db, user.id, embedder=EMB)
    before = db.scalar(select(JobMatch).where(JobMatch.job_id == job.id))
    n_before = len(before.matched_skills)
    rs.upload_resume(db, user.id, "cv.docx", make_docx())
    db.commit()
    ms.match_jobs(db, user.id, embedder=EMB)       # resume changed -> stale -> rescored
    db.expire_all()
    after = db.scalar(select(JobMatch).where(JobMatch.job_id == job.id))
    assert len(after.matched_skills) > n_before and after.resume_id is not None


def test_unchanged_jobs_are_not_rescored(db, user):
    ingest(db, user, description=GOOD_DESC)
    assert ms.match_jobs(db, user.id, embedder=EMB).scored == 1
    again = ms.match_jobs(db, user.id, embedder=EMB)
    assert (again.scored, again.unchanged) == (0, 1)
    profile = db.scalar(select(Profile).where(Profile.user_id == user.id))
    profile.preferred_locations = ["Mumbai"]
    db.commit()
    after_edit = ms.match_jobs(db, user.id, embedder=EMB)
    assert after_edit.scored == 1 and after_edit.by_category["not_relevant"] == 1


def test_closed_jobs_are_not_scored(db, user):
    j = ingest(db, user, description=GOOD_DESC).job
    j.status = JobStatus.CLOSED.value
    db.commit()
    assert ms.match_jobs(db, user.id, embedder=EMB).scored == 0


def test_needs_target_roles(db, user):
    db.scalar(select(Profile).where(Profile.user_id == user.id)).target_roles = []
    db.commit()
    with pytest.raises(ms.MatchingError, match="target role"):
        ms.match_jobs(db, user.id, embedder=EMB)

# ------------------------------------------------------------ labels & training


def _labelled_jobs(db, user, n_each=20):
    for i in range(n_each):
        j = ingest(db, user, company=f"Good {i}", title="Python Backend Developer",
                   description=GOOD_DESC).job
        ms.label_job(db, user.id, j.id, True)
        k = ingest(db, user, company=f"Other {i}", title="Java Developer",
                   location="Noida", description="Java Spring Boot Kafka microservices " * 4).job
        ms.label_job(db, user.id, k.id, False)
    db.commit()


def test_training_needs_enough_labels(db, user):
    j = ingest(db, user).job
    ms.label_job(db, user.id, j.id, True)
    db.commit()
    with pytest.raises(NotEnoughLabels):
        ms.train_model(db, user.id, embedder=EMB)


def test_train_evaluate_save_and_use_model(db, user):
    _labelled_jobs(db, user)
    assert ms.label_counts(db, user.id) == {"relevant": 20, "not_relevant": 20}
    out = ms.train_model(db, user.id, embedder=EMB, activate=True)
    assert out.activated and out.model.version == 1 and out.model.n_samples == 40
    assert "cross_validation" in out.model.metrics and "rules_baseline" in out.model.metrics
    assert (settings.STORAGE_DIR / out.model.storage_key).exists()

    s = ms.match_jobs(db, user.id, embedder=EMB)    # model change -> rescored
    assert s.model_version == 1 and s.scored == 40
    m = db.scalar(select(JobMatch).where(JobMatch.model_version == 1).limit(1))
    assert m.model_probability is not None
    assert any("trained model" in r for r in m.reasons)


def test_model_not_activated_unless_better_than_rules(db, user, monkeypatch):
    _labelled_jobs(db, user)
    from app.ml import classifier
    real = classifier.train

    def no_better(*a, **kw):
        report = real(*a, **kw)
        report.beats_rules = False
        return report
    monkeypatch.setattr(classifier, "train", no_better)
    out = ms.train_model(db, user.id, embedder=EMB)
    assert not out.activated and "Not activated" in out.message
    assert db.scalar(select(func.count()).select_from(MLModel).where(MLModel.is_active)) == 0


def test_switch_back_to_rules_only(db, user):
    _labelled_jobs(db, user)
    ms.train_model(db, user.id, embedder=EMB, activate=True)
    ms.set_active_model(db, user.id, None)
    assert ms.match_jobs(db, user.id, embedder=EMB).model_version is None


def test_label_other_users_job_rejected(db, user, other_user):
    j = ingest(db, other_user).job
    with pytest.raises(ms.MatchingError):
        ms.label_job(db, user.id, j.id, True)
