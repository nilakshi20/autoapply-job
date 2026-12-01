from datetime import datetime, timedelta, timezone

import jwt
import pytest

from app.config.settings import settings
from app.core.security import create_access_token, hash_password
from app.models import Profile
from app.services.user_service import create_user
from tests.conftest import TEST_PASSWORD


def login(client, email="me@example.com", password=TEST_PASSWORD):
    return client.post("/auth/login", data={"username": email, "password": password})


def test_login_and_me(client, user):
    r = login(client)
    assert r.status_code == 200
    token = r.json()["access_token"]
    me = client.get("/auth/me", headers={"Authorization": f"Bearer {token}"})
    assert me.status_code == 200 and me.json()["email"] == "me@example.com"


def test_login_email_case_insensitive(client, user):
    assert login(client, email="ME@Example.com").status_code == 200


@pytest.mark.parametrize("email,password", [
    ("me@example.com", "wrong-password-123"),
    ("nobody@example.com", TEST_PASSWORD),
])
def test_bad_credentials_same_error(client, user, email, password):
    r = login(client, email, password)
    assert r.status_code == 401 and r.json()["detail"] == "Incorrect email or password"


def test_me_requires_valid_token(client, user):
    assert client.get("/auth/me").status_code == 401
    bad = {"Authorization": "Bearer not.a.token"}
    assert client.get("/auth/me", headers=bad).status_code == 401


def test_tampered_and_expired_tokens_rejected(client, user):
    forged = jwt.encode({"sub": str(user.id), "iat": datetime.now(timezone.utc),
                         "exp": datetime.now(timezone.utc) + timedelta(hours=1),
                         "type": "access"}, "x" * 40, algorithm="HS256")
    expired = jwt.encode({"sub": str(user.id), "iat": datetime.now(timezone.utc) - timedelta(hours=2),
                          "exp": datetime.now(timezone.utc) - timedelta(hours=1),
                          "type": "access"}, settings.JWT_SECRET_KEY, algorithm="HS256")
    for token in (forged, expired):
        r = client.get("/auth/me", headers={"Authorization": f"Bearer {token}"})
        assert r.status_code == 401


def test_token_for_deleted_user_rejected(client, db, user):
    token = create_access_token(user.id)
    db.delete(user)
    db.commit()
    assert client.get("/auth/me", headers={"Authorization": f"Bearer {token}"}).status_code == 401


def test_weak_passwords_rejected():
    with pytest.raises(ValueError):
        hash_password("short")
    with pytest.raises(ValueError):
        hash_password("x" * 73)


def test_duplicate_email_rejected(db, user):
    with pytest.raises(ValueError):
        create_user(db, "Me@Example.com", TEST_PASSWORD)


def test_new_user_gets_seeded_profile(db, user):
    profile = db.query(Profile).filter_by(user_id=user.id).one()
    assert "Python Developer" in profile.target_roles
    assert profile.daily_target == 50 and float(profile.min_ctc_lpa) == 8
