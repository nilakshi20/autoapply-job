"""Test setup: a separate `<db>_test` database, built with the real Alembic
migrations, emptied after every test. Your real database is never touched."""
from pathlib import Path

import pytest
from alembic import command
from alembic.config import Config
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, text
from sqlalchemy.engine import make_url
from sqlalchemy.orm import sessionmaker

from app.database.db import DATABASE_URL
from app.database.session import get_db
from app.main import app
from app.services.user_service import create_user

BACKEND = Path(__file__).resolve().parents[1]
TEST_PASSWORD = "correct-horse-battery"

_base_url = make_url(DATABASE_URL)
TEST_URL = _base_url.set(database=f"{_base_url.database}_test")


def alembic_config(connection) -> Config:
    cfg = Config(str(BACKEND / "alembic.ini"))
    cfg.set_main_option("script_location", str(BACKEND / "alembic"))
    cfg.attributes["connection"] = connection
    return cfg


def _ensure_test_database() -> None:
    admin = create_engine(_base_url.set(database="postgres"), isolation_level="AUTOCOMMIT")
    with admin.connect() as conn:
        exists = conn.execute(text("SELECT 1 FROM pg_database WHERE datname = :n"),
                              {"n": TEST_URL.database}).scalar()
        if not exists:
            conn.execute(text(f'CREATE DATABASE "{TEST_URL.database}"'))
    admin.dispose()


@pytest.fixture(scope="session")
def engine():
    _ensure_test_database()
    eng = create_engine(TEST_URL, pool_size=20, max_overflow=10)
    with eng.begin() as conn:
        conn.execute(text("DROP SCHEMA public CASCADE; CREATE SCHEMA public;"))
    with eng.begin() as conn:
        command.upgrade(alembic_config(conn), "head")
    yield eng
    eng.dispose()


@pytest.fixture(scope="session")
def SessionTest(engine):
    return sessionmaker(bind=engine, autoflush=False)


_TABLES = ("job_matches, job_embeddings, job_labels, ml_models, "
           "application_events, applications, jobs, job_identities, job_sources, "
           "companies, resumes, pipeline_runs, profiles, users")


@pytest.fixture
def db(SessionTest, engine):
    session = SessionTest()
    yield session
    session.close()
    with engine.begin() as conn:
        conn.execute(text(f"TRUNCATE {_TABLES} RESTART IDENTITY CASCADE"))


@pytest.fixture(autouse=True)
def _isolated_storage_and_embedder(tmp_path, monkeypatch):
    """Files go to a temp folder (never real storage); matching uses a fast,
    deterministic embedder instead of downloading the real model."""
    from app.config.settings import settings
    from app.services import matching_service
    from tests.ml_helpers import FakeEmbedder
    monkeypatch.setattr(settings, "STORAGE_DIR", tmp_path / "storage")
    monkeypatch.setattr(matching_service, "default_embedder", lambda: FakeEmbedder())


@pytest.fixture
def user(db):
    u = create_user(db, "me@example.com", TEST_PASSWORD)
    db.commit()
    return u


@pytest.fixture
def other_user(db):
    u = create_user(db, "someone-else@example.com", TEST_PASSWORD)
    db.commit()
    return u


@pytest.fixture
def client(SessionTest, db):
    def _get_db():
        s = SessionTest()
        try:
            yield s
        finally:
            s.close()

    app.dependency_overrides[get_db] = _get_db
    yield TestClient(app)
    app.dependency_overrides.clear()
