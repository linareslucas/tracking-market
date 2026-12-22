"""Test fixtures. Integration tests need PostgreSQL (pgvector image); set
VEILLE_TEST_DATABASE_URL or run `docker compose up -d db` (defaults below)."""

import os
from pathlib import Path

import pytest
from sqlalchemy import create_engine, text
from sqlalchemy.engine import make_url

TEST_DB_URL = os.environ.get(
    "VEILLE_TEST_DATABASE_URL", "postgresql+psycopg://veille:veille@localhost:5432/veille_test"
)
FIXTURES = Path(__file__).parent / "fixtures"
TABLES = [
    "daily_picks",
    "agency_fit",
    "agency_documents",
    "digests_sent",
    "comments",
    "procedure_reads",
    "favorites",
    "procedure_state",
    "llm_usage",
    "match_feedback",
    "search_matches",
    "saved_searches",
    "synonyms",
    "user_sessions",
    "users",
    "dedup_candidates",
    "notice_procedure_links",
    "procedure_identifiers",
    "procedure_sources",
    "lots",
    "procedures",
    "organizations",
    "notices",
    "raw_documents",
    "connector_runs",
    "connector_state",
    "jobs",
]
REFERENCE_TABLES = ["cpv_codes", "nuts_codes", "departments", "regions"]


def _ensure_database(url: str) -> None:
    u = make_url(url)
    admin = create_engine(u.set(database="postgres"), isolation_level="AUTOCOMMIT")
    with admin.connect() as conn:
        if not conn.scalar(text("SELECT 1 FROM pg_database WHERE datname = :n"), {"n": u.database}):
            conn.execute(text(f'CREATE DATABASE "{u.database}"'))
    admin.dispose()


@pytest.fixture(scope="session")
def engine():
    try:
        _ensure_database(TEST_DB_URL)
    except Exception as exc:  # pragma: no cover - environment dependent
        pytest.skip(f"PostgreSQL not available: {exc}")
    from alembic import command
    from alembic.config import Config

    os.environ["VEILLE_DATABASE_URL"] = TEST_DB_URL
    from veille.config import get_settings

    get_settings.cache_clear()
    cfg = Config(str(Path(__file__).parents[1] / "alembic.ini"))
    command.upgrade(cfg, "head")
    eng = create_engine(TEST_DB_URL)
    yield eng
    eng.dispose()


@pytest.fixture
def db(engine):
    with engine.begin() as conn:
        conn.execute(text(f"TRUNCATE {', '.join(TABLES)} RESTART IDENTITY CASCADE"))
    return engine


@pytest.fixture
def store(tmp_path):
    from veille.storage import RawStore

    return RawStore(tmp_path / "raw")


@pytest.fixture
def client(db):
    """FastAPI test client bound to the test database."""
    from fastapi.testclient import TestClient

    from veille.api.auth_routes import throttle
    from veille.db import get_engine

    get_engine.cache_clear()
    throttle._failures.clear()
    from veille.api.main import app

    with TestClient(app, headers={"X-Requested-With": "veille"}) as c:
        yield c


@pytest.fixture
def make_user(db):
    from sqlalchemy.orm import Session

    from veille.auth import hash_password
    from veille.models import User

    def _make(email="alice@example.org", password="correct horse battery", **kw):
        with Session(db) as s:
            user = User(
                email=email,
                name=kw.pop("name", "Alice"),
                password_hash=hash_password(password),
                **kw,
            )
            s.add(user)
            s.commit()
            return user.id

    return _make


@pytest.fixture
def logged_in(client, make_user):
    make_user()
    r = client.post(
        "/api/auth/login", json={"email": "alice@example.org", "password": "correct horse battery"}
    )
    assert r.status_code == 200
    return client
