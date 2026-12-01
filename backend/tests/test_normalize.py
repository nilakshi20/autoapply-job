import pytest

from app.utils.normalize import (canonicalize_url, company_core, locations_compatible,
                                 normalize_company, normalize_location,
                                 normalize_title, role_signature)


@pytest.mark.parametrize("raw", [
    "ABC Company", "ABC Company Pvt. Ltd.", "abc company private limited",
    "ABC COMPANY (India)", "  ABC   Company, Inc.  ",
])
def test_company_variants_normalize_equal(raw):
    assert normalize_company(raw) == "abc"  # "company" is a legal suffix


def test_company_core_drops_generic_words():
    assert company_core(normalize_company("ABC Technologies Pvt Ltd")) == "abc"
    assert company_core(normalize_company("Technologies Ltd")) == "technologies"


def test_company_ampersand():
    assert normalize_company("Johnson & Johnson") == normalize_company("Johnson and Johnson")


@pytest.mark.parametrize("raw", [
    "Python Developer", "python developer", "Python Dev", "Python Developer - Noida",
    "Python Developer | Remote", "Python Developer (2-4 yrs)", "Python Developer - REQ1234", "Python Engineer",
])
def test_title_variants_normalize_equal(raw):
    assert normalize_title(raw) == "python engineer"


def test_title_keeps_meaningful_brackets():
    assert normalize_title("ML Engineer (NLP)") != normalize_title("ML Engineer (Computer Vision)")
    assert normalize_title("Python Developer (Remote)") == "python engineer"
    assert normalize_title("Python Developer [Noida]") == "python engineer"


def test_title_keeps_meaningful_suffix():
    assert normalize_title("Python Developer - Backend") == "python engineer back end"


def test_title_expands_abbreviations():
    assert normalize_title("Sr. ML Engg") == "senior machine learning engineer"
    assert normalize_title("Gen AI Engineer") == normalize_title("GenAI Engineer")
    assert normalize_title("Back-end Developer") == normalize_title("Backend Developer")


@pytest.mark.parametrize("raw,cities,remote", [
    ("Noida, Uttar Pradesh, India", {"noida"}, False),
    ("Noida Sector 62", {"noida"}, False),
    ("Gurgaon, Haryana", {"gurugram"}, False),
    ("Bengaluru / Bangalore", {"bengaluru"}, False),
    ("Remote (India)", set(), True),
    ("Hybrid - Noida", {"noida"}, False),
    ("Delhi NCR", {"delhi ncr"}, False),
    ("New Delhi or Noida", {"delhi", "noida"}, False),
    (None, set(), False),
])
def test_location_normalization(raw, cities, remote):
    loc = normalize_location(raw)
    assert loc.cities == frozenset(cities)
    assert loc.remote is remote


def test_location_compatibility():
    n = normalize_location
    assert locations_compatible(n("Noida"), n("Noida, UP"))
    assert locations_compatible(n("Noida"), n("Delhi NCR"))        # region covers city
    assert locations_compatible(n("Noida"), n("Remote"))           # fail closed
    assert locations_compatible(n("Noida"), n(None))               # unknown: fail closed
    assert not locations_compatible(n("Noida"), n("Bengaluru"))
    assert not locations_compatible(n("Delhi NCR"), n("Mumbai"))


def test_canonical_url_strips_tracking():
    a = canonicalize_url("https://www.Example.com/jobs/123/?utm_source=x&ref=li#apply")
    b = canonicalize_url("http://example.com/jobs/123")
    assert a == b == "https://example.com/jobs/123"


def test_canonical_url_keeps_id_params():
    assert canonicalize_url("https://boards.greenhouse.io/acme?gh_jid=42&utm_x=1") \
        == "https://boards.greenhouse.io/acme?gh_jid=42"
    assert canonicalize_url("") is None
    assert canonicalize_url("not a url") is None


def test_identity_key_same_across_platform_formats():
    linkedin = role_signature("ABC Company Pvt. Ltd.", "Python Developer", "Noida, Uttar Pradesh, India")
    naukri = role_signature("ABC Company", "Python Developer - Noida", "Noida")
    assert linkedin.identity_hash == naukri.identity_hash


def test_role_signature_rejects_empty():
    with pytest.raises(ValueError):
        role_signature("Pvt Ltd", "Python Developer", None)
    with pytest.raises(ValueError):
        role_signature("ABC", "  ", None)
