import pytest

from app.api.companies import get_http
from app.main import app
from tests.conftest import TEST_PASSWORD
from tests.fake_sources import GH, LEVER, FakeAPI, gh_job, lever_posting


@pytest.fixture
def api():
    fake = (FakeAPI()
            .add(GH, "/v1/boards/abc/jobs", {"jobs": [gh_job(1), gh_job(2, "ML Engineer")]})
            .add(LEVER, "/v0/postings/acme", [lever_posting("p1")])
            .add("acme.example", "/careers", '<a href="https://jobs.lever.co/acme">Jobs</a>')
            .add("plain.example", "/", "<html>no board here</html>"))

    def override():
        with fake.client() as http:
            yield http

    app.dependency_overrides[get_http] = override
    yield fake


def auth(client, email="me@example.com"):
    token = client.post("/auth/login", data={"username": email, "password": TEST_PASSWORD}
                        ).json()["access_token"]
    return {"Authorization": f"Bearer {token}"}


def test_requires_login(client, user):
    assert client.get("/companies").status_code == 401
    assert client.post("/companies", json={"name": "X"}).status_code == 401


def test_create_with_auto_detect_from_custom_page(client, user, api):
    h = auth(client)
    r = client.post("/companies", headers=h,
                    json={"name": "Acme", "careers_url": "https://acme.example/careers"})
    assert r.status_code == 201, r.text
    body = r.json()
    assert body["detection"] == "Detected lever board 'acme'"
    assert body["company"]["sources"][0]["platform"] == "lever"


def test_create_with_explicit_source_then_sync(client, user, api):
    h = auth(client)
    r = client.post("/companies", headers=h, json={
        "name": "ABC Company", "sources": [{"platform": "greenhouse", "identifier": "abc"}]})
    source_id = r.json()["company"]["sources"][0]["id"]
    sync = client.post(f"/sources/{source_id}/sync", headers=h)
    assert sync.status_code == 200 and sync.json()["created"] == 2
    src = next(s for s in client.get("/sources", headers=h).json() if s["id"] == source_id)
    assert src["last_success_at"] is not None


def test_detection_failure_still_saves_company(client, user, api):
    r = client.post("/companies", headers=auth(client),
                    json={"name": "Plain", "careers_url": "https://plain.example/"})
    assert r.status_code == 201
    assert "Couldn't detect" in r.json()["detection"]
    assert r.json()["company"]["sources"] == []


def test_edit_enable_disable_delete(client, user, api):
    h = auth(client)
    cid = client.post("/companies", headers=h, json={"name": "ABC Company"}).json()["company"]["id"]
    r = client.patch(f"/companies/{cid}", headers=h, json={"enabled": False, "notes": "paused"})
    assert r.json()["enabled"] is False and r.json()["notes"] == "paused"
    sid = client.post(f"/companies/{cid}/sources", headers=h,
                      json={"platform": "greenhouse", "identifier": "abc"}).json()["id"]
    assert client.patch(f"/sources/{sid}", headers=h, json={"enabled": False}).json()["enabled"] is False
    assert client.delete(f"/companies/{cid}", headers=h).status_code == 204
    assert client.get("/companies", headers=h).json() == []
    assert client.get("/sources", headers=h).json() == []


def test_duplicate_company_is_409(client, user, api):
    h = auth(client)
    client.post("/companies", headers=h, json={"name": "ABC Company"})
    r = client.post("/companies", headers=h, json={"name": "ABC Company Pvt Ltd"})
    assert r.status_code == 409


def test_invalid_source_is_422(client, user, api):
    h = auth(client)
    cid = client.post("/companies", headers=h, json={"name": "ABC"}).json()["company"]["id"]
    r = client.post(f"/companies/{cid}/sources", headers=h,
                    json={"platform": "naukri", "identifier": "abc"})
    assert r.status_code == 422 and "no authorized job API" in r.json()["detail"]


def test_users_cannot_see_or_touch_each_others_companies(client, user, other_user, api):
    mine = auth(client)
    theirs = auth(client, "someone-else@example.com")
    cid = client.post("/companies", headers=mine, json={"name": "Secret Target"}).json()["company"]["id"]
    assert client.get("/companies", headers=theirs).json() == []
    assert client.patch(f"/companies/{cid}", headers=theirs, json={"enabled": False}).status_code == 404
    assert client.delete(f"/companies/{cid}", headers=theirs).status_code == 404
    assert client.post(f"/companies/{cid}/sources", headers=theirs,
                       json={"platform": "greenhouse", "identifier": "x"}).status_code == 404


def test_detect_endpoint_verifies_board(client, user, api):
    r = client.post("/sources/detect", headers=auth(client),
                    json={"url": "https://boards.greenhouse.io/abc"})
    assert r.json() == [{"platform": "greenhouse", "identifier": "abc", "config": {},
                         "open_jobs": 2, "error": None}]


def test_adzuna_search_source(client, user, api):
    r = client.post("/sources", headers=auth(client),
                    json={"platform": "adzuna", "identifier": "profile-search"})
    assert r.status_code == 201
    assert r.json()["config"]["country"] == "in"
