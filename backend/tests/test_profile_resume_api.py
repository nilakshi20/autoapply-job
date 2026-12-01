from tests.conftest import TEST_PASSWORD
from tests.factories import ingest
from tests.ml_helpers import make_docx, make_pdf


def auth(client, email="me@example.com"):
    token = client.post("/auth/login", data={"username": email, "password": TEST_PASSWORD}
                        ).json()["access_token"]
    return {"Authorization": f"Bearer {token}"}


def test_profile_get_and_update(client, user):
    h = auth(client)
    p = client.get("/profile", headers=h).json()
    assert p["daily_target"] == 50 and "Python Developer" in p["target_roles"]
    p.update(target_roles=["Python Developer", " python developer ", "LLM Engineer"],
             work_modes=["remote"], min_ctc_lpa=10)
    r = client.put("/profile", headers=h, json=p)
    assert r.status_code == 200, r.text
    assert r.json()["target_roles"] == ["Python Developer", "LLM Engineer"]   # deduped
    assert client.get("/profile", headers=h).json()["min_ctc_lpa"] == "10.00"


def test_profile_validation(client, user):
    h = auth(client)
    p = client.get("/profile", headers=h).json()
    for bad in [{"target_roles": []}, {"work_modes": ["moon"]}, {"daily_target": 500},
                {"min_experience_years": 5, "max_experience_years": 2}]:
        assert client.put("/profile", headers=h, json={**p, **bad}).status_code == 422, bad


def test_resume_upload_list_default_delete(client, user):
    h = auth(client)
    r = client.post("/resumes", headers=h, files={"file": ("cv.docx", make_docx())})
    assert r.status_code == 201, r.text
    body = r.json()
    assert body["is_default"] and "FastAPI" in body["parsed_skills"]
    assert "parsed_text" not in body and "storage_key" not in body     # never exposed
    second = client.post("/resumes", headers=h, data={"make_default": "false"},
                         files={"file": ("cv.pdf", make_pdf())}).json()
    assert not second["is_default"]
    assert client.post(f"/resumes/{second['id']}/default", headers=h).json()["is_default"]
    assert client.delete(f"/resumes/{body['id']}", headers=h).status_code == 204
    assert [x["id"] for x in client.get("/resumes", headers=h).json()] == [second["id"]]


def test_bad_resume_rejected(client, user):
    r = client.post("/resumes", headers=auth(client),
                    files={"file": ("cv.pdf", b"MZ not really a pdf")})
    assert r.status_code == 422 and "Not a real PDF" in r.json()["detail"]


def test_resumes_private_between_users(client, user, other_user):
    mine = auth(client)
    rid = client.post("/resumes", headers=mine, files={"file": ("cv.pdf", make_pdf())}).json()["id"]
    theirs = auth(client, "someone-else@example.com")
    assert client.get("/resumes", headers=theirs).json() == []
    assert client.delete(f"/resumes/{rid}", headers=theirs).status_code == 404
    assert client.post(f"/resumes/{rid}/default", headers=theirs).status_code == 404


def test_matching_endpoints(client, db, user):
    h = auth(client)
    job = ingest(db, user, title="Python Backend Developer",
                 description="Python FastAPI PostgreSQL Docker AWS LLMs RAG backend " * 3).job
    run = client.post("/matching/run", headers=h, json={})
    assert run.status_code == 200 and run.json()["scored"] == 1
    m = client.get(f"/jobs/{job.id}/match", headers=h).json()
    assert m["category"] in ("excellent", "good") and m["reasons"]
    lab = client.put(f"/jobs/{job.id}/label", headers=h, json={"relevant": True})
    assert lab.json()["relevant"] == 1
    train = client.post("/ml/train", headers=h, json={})
    assert train.status_code == 422 and "at least 30" in train.json()["detail"]
    assert client.get("/ml/models", headers=h).json() == []
