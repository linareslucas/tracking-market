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
