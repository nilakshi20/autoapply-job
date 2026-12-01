from decimal import Decimal

import pytest

from app.integrations.detect import Detected, detect, detect_from_html, detect_from_url
from app.models.enums import Platform
from app.utils.extract import parse_experience, parse_lpa_salary, work_mode_from_text
from app.utils.html_text import html_to_text
from tests.fake_sources import FakeAPI

G, L, A = Platform.GREENHOUSE, Platform.LEVER, Platform.ASHBY


@pytest.mark.parametrize("url,expected", [
    ("https://boards.greenhouse.io/airbnb", Detected(G, "airbnb")),
    ("https://job-boards.greenhouse.io/airbnb/jobs/123", Detected(G, "airbnb")),
    ("https://boards.greenhouse.io/embed/job_board?for=acme", Detected(G, "acme")),
    ("boards-api.greenhouse.io/v1/boards/acme/jobs", Detected(G, "acme")),
    ("https://jobs.lever.co/spotify/abc-123", Detected(L, "spotify")),
    ("https://jobs.eu.lever.co/acme", Detected(L, "acme", {"region": "eu"})),
    ("https://jobs.ashbyhq.com/openai", Detected(A, "openai")),
    ("https://www.jobs.ashbyhq.com/openai/xyz/application", Detected(A, "openai")),
    ("https://example.com/careers", None),
    ("https://boards.greenhouse.io/embed/job_board", None),
    ("https://jobs.lever.co/", None),
])
def test_detect_from_url(url, expected):
    assert detect_from_url(url) == expected


def test_detect_from_embedded_html():
    page = """<html><script src="https://boards.greenhouse.io/embed/job_board/js?for=acme"></script>
              <a href="https://jobs.lever.co/acme-labs">Old board</a>
              <a href="https://boards.greenhouse.io/embed/job_board/js?for=acme">dup</a></html>"""
    assert detect_from_html(page) == [Detected(G, "acme"), Detected(L, "acme-labs")]


def test_detect_fetches_custom_careers_page():
    api = FakeAPI().add("acme.example", "/careers",
                        '<iframe src="https://jobs.ashbyhq.com/acme?embed=js"></iframe>')
    with api.client() as http:
        assert detect(http, "https://acme.example/careers") == [Detected(A, "acme")]


def test_detect_unreachable_page_returns_empty():
    api = FakeAPI().add("acme.example", "/", 500)
    with api.client() as http:
        assert detect(http, "https://acme.example/careers") == []

# ------------------------------------------------------------ extraction


@pytest.mark.parametrize("text,expected", [
    ("We need 2-4 years of experience in Python", (2, 4)),
    ("Experience: 2 to 3 yrs", (2, 3)),
    ("3+ years building APIs", (3, None)),
    ("Minimum 5 years of relevant experience", (5, None)),
    ("at least 2 years", (2, None)),
    ("4 years of hands-on experience with Django", (4, None)),
    ("Founded 10 years ago, we are a team of 50", (None, None)),
    ("1.5-3 years", (Decimal("1.5"), 3)),
    ("", (None, None)),
])
def test_parse_experience(text, expected):
    lo, hi = parse_experience(text)
    assert (lo, hi) == tuple(None if v is None else Decimal(v) for v in expected)


@pytest.mark.parametrize("text,expected", [
    ("CTC: 8-12 LPA", (800_000, 1_200_000)),
    ("₹ 10 to 15 lakhs per annum", (1_000_000, 1_500_000)),
    ("Salary 6.5 - 9 L.P.A.", (650_000, 900_000)),
    ("Competitive salary", (None, None)),
    ("12-8 LPA", (None, None)),
])
def test_parse_lpa_salary(text, expected):
    lo, hi = parse_lpa_salary(text)
    assert (lo, hi) == tuple(None if v is None else Decimal(v) for v in expected)


def test_work_mode_from_text():
    assert work_mode_from_text("Noida (Hybrid)") == "hybrid"
    assert work_mode_from_text("Remote - India") == "remote"
    assert work_mode_from_text("Work from office, Noida") == "onsite"
    assert work_mode_from_text("Noida") is None


def test_html_to_text():
    text = html_to_text("<div><h3>About</h3><p>Hello&nbsp;<b>world</b></p><ul><li>One</li>"
                        "<li>Two</li></ul><script>evil()</script></div>")
    assert text == "About\n\nHello world\n\n- One\n- Two"
    assert html_to_text("&lt;p&gt;Escaped&lt;/p&gt;", escaped=True) == "Escaped"
    assert html_to_text(None) is None
