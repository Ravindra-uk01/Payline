"""Shared test setup. Tests run against a REAL Postgres (TEST_DATABASE_URL),
never an in-memory mock, because transaction and race behaviour is what we test.

At the start of the session the test database is reset to an empty public
schema and every migration is applied with the real migration runner.
"""

import os
import subprocess
import sys
from pathlib import Path

import psycopg
import pytest

ROOT = Path(__file__).resolve().parent.parent


def _load_dotenv() -> None:
    env_file = ROOT / ".env"
    if env_file.exists():
        for line in env_file.read_text(encoding="utf-8").splitlines():
            line = line.strip()
            if line and not line.startswith("#") and "=" in line:
                key, value = line.split("=", 1)
                os.environ.setdefault(key.strip(), value.strip())


_load_dotenv()
TEST_DATABASE_URL = os.environ.get("TEST_DATABASE_URL")
if not TEST_DATABASE_URL:
    raise RuntimeError("Set TEST_DATABASE_URL (see .env.example) to run the tests.")

# The app under test must talk to the test database, never the dev one.
# TEST_APP_DATABASE_URL (optional) routes only the APP through a transaction-mode
# pooler (e.g. local PgBouncer), as in production on Neon; the tests' own setup and
# migrations keep using the direct TEST_DATABASE_URL, as migrations do in production.
APP_DATABASE_URL = os.environ.get("TEST_APP_DATABASE_URL") or TEST_DATABASE_URL
os.environ["DATABASE_URL"] = APP_DATABASE_URL


def run_migrations() -> subprocess.CompletedProcess:
    env = {**os.environ, "MIGRATION_DATABASE_URL": TEST_DATABASE_URL}
    return subprocess.run(
        [sys.executable, str(ROOT / "scripts" / "migrate.py")],
        env=env, capture_output=True, text=True, cwd=ROOT,
    )


@pytest.fixture(scope="session", autouse=True)
def migrated_database():
    with psycopg.connect(TEST_DATABASE_URL, autocommit=True) as conn:
        conn.execute("DROP SCHEMA public CASCADE")
        conn.execute("CREATE SCHEMA public")
    result = run_migrations()
    assert result.returncode == 0, result.stdout + result.stderr
    yield


@pytest.fixture
def db():
    """A plain autocommit connection for setting up and inspecting state."""
    with psycopg.connect(TEST_DATABASE_URL, autocommit=True) as conn:
        yield conn


@pytest.fixture
def client():
    from fastapi.testclient import TestClient

    from app.config import get_settings
    from app.main import app

    get_settings.cache_clear()
    with TestClient(app) as c:
        yield c


IDENTITIES = {
    "alder_feed": ("alder", "feed"),
    "alder_operations": ("alder", "operations"),
    "alder_finance": ("alder", "finance"),
    "birch_feed": ("birch", "feed"),
    "birch_operations": ("birch", "operations"),
    "birch_finance": ("birch", "finance"),
}


@pytest.fixture
def tokens(db):
    """Fresh credentials for every test: {identity: raw token}. Only hashes reach the DB."""
    from app.core.security import generate_token, hash_token

    db.execute("TRUNCATE credentials")
    issued = {}
    for identity, (company, role) in IDENTITIES.items():
        token = generate_token()
        db.execute(
            "INSERT INTO credentials (token_hash, identity, company_id, role) VALUES (%s, %s, %s, %s)",
            (hash_token(token), identity, company, role),
        )
        issued[identity] = token
    return issued


def bearer(token: str) -> dict:
    return {"Authorization": f"Bearer {token}"}


@pytest.fixture
def clean(db):
    """Empty business tables before a test (credentials are handled by `tokens`)."""
    db.execute("TRUNCATE documents, revisions, events")


def upsert(event_id, document_id, revision, supplier="Kite Bearings", visibility="operations",
           excerpt="Schedule.\nPayment terms: net 30 days."):
    return {"event_id": event_id, "document_id": document_id, "revision": revision, "operation": "upsert",
            "supplier": supplier, "visibility": visibility, "excerpt": excerpt}


def withdraw(event_id, document_id, revision):
    return {"event_id": event_id, "document_id": document_id, "revision": revision, "operation": "withdraw"}


def doc_state(db, company, document_id):
    """(revision, state, supplier, visibility, excerpt) or None."""
    return db.execute(
        "SELECT revision, state, supplier, visibility, excerpt FROM documents "
        "WHERE company_id = %s AND document_id = %s", (company, document_id),
    ).fetchone()


def table_counts(db):
    return {t: db.execute(f"SELECT count(*) FROM {t}").fetchone()[0] for t in ("events", "revisions", "documents")}
