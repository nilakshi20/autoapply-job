import io
import zipfile
from datetime import date
from decimal import Decimal

import numpy as np
import pytest

from app.ml import classifier
from app.ml.resume_parser import (InvalidResume, detect_kind, estimate_experience_years,
                                  parse_resume)
from app.ml.scorer import (Candidate, JobFacts, MatchCategory, blend_with_model,
                           experience_component, location_component, role_component,
                           score_job, skills_component)
from app.ml.skills import canonicalize, extract_skills
from tests.ml_helpers import RESUME_TEXT, FakeEmbedder, make_docx, make_pdf

MB = 1024 * 1024
ROLES = ["AI/ML Engineer", "Python Developer", "Python Backend Developer",
         "Generative AI Engineer", "Agentic AI Developer"]
EMB = FakeEmbedder()

# ------------------------------------------------------------ skills


def test_extract_skills_aliases_and_boundaries():
    found = extract_skills("Postgres, k8s, sklearn, Gen AI, C++ and C#; RESTful services; "
                           "good communication; going forward")
    assert {"PostgreSQL", "Kubernetes", "Scikit-learn", "LLMs", "C++", "C#",
            "REST APIs"} <= found
    assert "Go" not in found  # "good"/"going" must not match Go


def test_canonicalize_keeps_unknown_skills():
    assert canonicalize(["postgres", "React", "Some Niche Tool"]) == \
        {"PostgreSQL", "React.js", "Some Niche Tool"}

# ------------------------------------------------------------ resume files


def test_detect_kind_validates_content():
    assert detect_kind("cv.pdf", make_pdf(), 5 * MB) == "pdf"
    assert detect_kind("cv.docx", make_docx(), 5 * MB) == "docx"
    for name, data, msg in [
        ("cv.pdf", b"MZ\x90\x00 this is an exe", "Not a real PDF"),
        ("cv.docx", b"%PDF-1.4 renamed", "Not a real DOCX"),
        ("cv.exe", make_pdf(), "Only PDF and DOCX"),
        ("cv.pdf", b"", "empty"),
        ("cv.pdf", b"%PDF-" + b"x" * (6 * MB), "larger than"),
    ]:
        with pytest.raises(InvalidResume, match=msg):
            detect_kind(name, data, 5 * MB)


def test_macro_enabled_docx_rejected():
    buf = io.BytesIO(make_docx())
    data = bytearray(buf.getvalue())
    out = io.BytesIO()
    with zipfile.ZipFile(io.BytesIO(bytes(data))) as src, zipfile.ZipFile(out, "w") as dst:
        for item in src.infolist():
            dst.writestr(item, src.read(item))
        dst.writestr("word/vbaProject.bin", b"macro")
    with pytest.raises(InvalidResume, match="Macro"):
        detect_kind("cv.docx", out.getvalue(), 5 * MB)


@pytest.mark.parametrize("kind,maker", [("pdf", make_pdf), ("docx", make_docx)])
def test_parse_resume(kind, maker):
    parsed = parse_resume(kind, maker())
    assert "FastAPI" in parsed.text
    assert {"Python", "FastAPI", "PostgreSQL", "LangChain", "RAG"} <= set(parsed.skills)
    assert parsed.warning is None


def test_scanned_resume_gets_warning():
    parsed = parse_resume("pdf", make_pdf("Scanned image"))
    assert parsed.skills == [] and "scanned" in parsed.warning


def test_experience_estimate_merges_and_skips_education():
    # Jun 2022 - Dec 2022 (6 mo) + Jan 2023 - Nov 2026 (46 mo) = 52 mo ~ 4.5 y;
    # the B.Tech 2018-2022 line is ignored
    assert estimate_experience_years(RESUME_TEXT, today=date(2026, 11, 15)) == Decimal("4.5")
    assert estimate_experience_years("No dates here") is None

# ------------------------------------------------------------ scorer


def candidate(**kw) -> Candidate:
    roles = kw.pop("roles", ROLES)
    vecs = EMB.embed(roles + ["Python FastAPI LLM RAG backend developer"])
    base = dict(target_roles=roles,
                skills={"Python", "FastAPI", "PostgreSQL", "LLMs", "RAG", "Docker", "AWS"},
                preferred_locations=["Noida", "Delhi NCR"], work_modes={"remote", "office"},
                min_years=Decimal(2), max_years=Decimal(3), min_ctc_lpa=Decimal(8),
                role_vectors=vecs[:-1], profile_vector=vecs[-1])
    base.update(kw)
    return Candidate(**base)


def job(title="Python Developer", location="Noida", desc="Python FastAPI backend LLM RAG",
        **kw) -> JobFacts:
    v = EMB.embed([title, f"{title}. {desc}"])
    base = dict(title=title, location=location, work_mode=None, experience_min=None,
                experience_max=None, salary_min=None, salary_max=None, salary_currency=None,
                skills=extract_skills(f"{title} {desc}"), title_vector=v[0], text_vector=v[1])
    base.update(kw)
    return JobFacts(**base)


@pytest.mark.parametrize("location,work_mode,expected", [
    ("Noida, Uttar Pradesh", None, "match"),
    ("Gurugram / Bengaluru", None, "match"),          # NCR covers Gurugram
    ("Remote - India", None, "remote_ok"),
    ("Bengaluru", "remote", "remote_ok"),
    ("US - Remote", None, "remote_other_country"),
    ("Bengaluru", None, "other_city"),
    ("San Francisco", None, "other_city"),
    (None, None, "unknown"),
])
def test_location_fit(location, work_mode, expected):
    assert location_component(candidate(), job(location=location, work_mode=work_mode))[1] == expected


def test_location_respects_work_modes():
    office_only = candidate(work_modes={"office"})
    assert location_component(office_only, job(location="Remote"))[1] == "remote_not_wanted"
    remote_only = candidate(work_modes={"remote"})
    assert location_component(remote_only, job(location="Noida"))[1] == "office_not_wanted"


@pytest.mark.parametrize("title,jmin,jmax,expected", [
    ("Python Developer", 2, 4, "fit"),
    ("Python Developer", 4, 6, "stretch"),
    ("Python Developer", 7, None, "too_senior"),
    ("Python Developer", 0, 1, "too_junior"),
    ("Staff Engineer", None, None, "likely_too_senior"),
    ("Senior Python Developer", None, None, "likely_stretch"),
    ("Python Intern", None, None, "too_junior"),
    ("Python Developer", None, None, "unknown"),
])
def test_experience_fit(title, jmin, jmax, expected):
    j = job(title=title, experience_min=None if jmin is None else Decimal(jmin),
            experience_max=None if jmax is None else Decimal(jmax))
    assert experience_component(candidate(), j)[1] == expected


def test_non_engineering_function_is_ruled_out_even_with_ai_words():
    r = score_job(candidate(), job(title="Enterprise GTM Lead, Inference and Agentic AI"))
    assert r.category == MatchCategory.NOT_RELEVANT and r.gated
    assert "sales role" in r.reasons[0]


def test_engineering_title_with_role_keyword_gets_boost():
    score, d = role_component(candidate(), job(title="Software Engineer, Backend - Payments"))
    assert score >= 0.75 and d["keywords"] == ["back end"]


def test_frontend_is_not_backend():
    _, d = role_component(candidate(), job(title="Frontend Engineer"))
    assert d["keywords"] == []


def test_skills_need_enough_evidence():
    c = candidate()
    one = job(desc="Python")                       # 1 skill listed, which you have
    assert skills_component(c, one)[0] == pytest.approx(1 / 5)
    many = job(desc="Python FastAPI PostgreSQL Docker AWS Kubernetes")
    score, matched, missing = skills_component(c, many)
    assert score == pytest.approx(5 / 6) and missing == ["Kubernetes"]


def test_good_job_scores_well_and_explains():
    r = score_job(candidate(), job(desc="Python FastAPI PostgreSQL Docker AWS LLMs RAG backend",
                                   experience_min=Decimal(2), experience_max=Decimal(4)))
    assert r.category in (MatchCategory.EXCELLENT, MatchCategory.GOOD) and not r.gated
    assert r.experience_fit == "fit" and r.location_fit == "match"
    assert any("skills: 7 of 7" in x for x in r.reasons)


def test_location_gate_caps_score():
    r = score_job(candidate(), job(location="Bengaluru",
                                   desc="Python FastAPI PostgreSQL Docker AWS LLMs RAG"))
    assert r.category == MatchCategory.NOT_RELEVANT and r.score <= 40
    assert "city you didn't choose" in r.reasons[0]


def test_salary_below_minimum_penalised():
    base = job(desc="Python FastAPI PostgreSQL Docker AWS")
    low = job(desc="Python FastAPI PostgreSQL Docker AWS", salary_min=Decimal(300000),
              salary_max=Decimal(500000), salary_currency="INR")
    assert score_job(candidate(), low).score == pytest.approx(score_job(candidate(), base).score - 10)


def test_skipped_embeddings_still_gate_on_location():
    r = score_job(candidate(), job(location="Mumbai", title_vector=None, text_vector=None))
    assert r.category == MatchCategory.NOT_RELEVANT and r.details["role"]["skipped"]


def test_model_cannot_override_a_hard_limit():
    gated = score_job(candidate(), job(location="Bengaluru"))
    assert blend_with_model(gated, 0.99).category == MatchCategory.NOT_RELEVANT
    ok = score_job(candidate(), job(desc="Python FastAPI PostgreSQL Docker AWS"))
    rule = ok.rule_score
    assert blend_with_model(ok, 0.0).score == pytest.approx(rule / 2, abs=0.01)

# ------------------------------------------------------------ classifier


def test_classifier_refuses_too_few_labels():
    X, y = np.random.rand(20, len(classifier.FEATURES)), np.array([0, 1] * 10)
    with pytest.raises(classifier.NotEnoughLabels, match="at least 30"):
        classifier.train(X, y, np.full(20, 50.0))


def test_classifier_trains_and_reports_against_rules():
    rng = np.random.default_rng(0)
    y = np.array([1] * 30 + [0] * 30)
    X = rng.random((60, len(classifier.FEATURES)))
    X[:, 1] += y * 0.8                    # 'semantic' separates the classes
    rules = np.where(rng.random(60) > 0.5, 60.0, 30.0)   # rules: coin flip
    report = classifier.train(X, y, rules)
    cv = report.metrics["cross_validation"]
    assert cv["roc_auc"] > 0.8 and report.beats_rules
    assert set(report.metrics["feature_weights"]) == set(classifier.FEATURES)
    assert report.n_samples == 60 and report.n_relevant == 30
