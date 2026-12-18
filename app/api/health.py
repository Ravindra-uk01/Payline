"""Liveness and readiness checks.

/healthz  - the process is up. No DB access, so a DB outage does not make the
            platform restart healthy containers in a loop.
/readyz   - the app can serve traffic: the DB answers and its schema is at the
            latest migration shipped in this image. Returns 503 otherwise.
"""

import logging
import re

import psycopg

from fastapi import APIRouter
from fastapi.responses import JSONResponse

from app.config import get_settings
from app.db.connection import get_pool

router = APIRouter(tags=["health"])
log = logging.getLogger("payline.health")

_VERSION_RE = re.compile(r"^(\d{4})_.*\.sql$")


def expected_schema_version() -> str | None:
    versions = [
        m.group(1)
        for p in get_settings().migrations_dir.glob("*.sql")
        if (m := _VERSION_RE.match(p.name))
    ]
    return max(versions) if versions else None


@router.get("/healthz")
def healthz() -> dict:
    return {"status": "ok"}


@router.get("/readyz")
def readyz() -> JSONResponse:
    expected = expected_schema_version()
    try:
        with get_pool().connection(timeout=5) as conn:
            row = conn.execute("SELECT max(version) FROM schema_migrations").fetchone()
        current = row[0] if row else None
    except psycopg.errors.UndefinedTable:
        # The database answered, but no migration has ever run on it.
        log.warning("readiness check failed: database not migrated")
        return JSONResponse(status_code=503, content={
            "status": "not_ready", "reason": "schema_not_migrated", "expected_version": expected})
    except Exception:
        log.warning("readiness check failed", exc_info=True)
        return JSONResponse(status_code=503, content={"status": "not_ready", "reason": "database_unavailable"})

    if current != expected:
        return JSONResponse(
            status_code=503,
            content={"status": "not_ready", "reason": "schema_mismatch",
                     "schema_version": current, "expected_version": expected},
        )
    return JSONResponse(content={"status": "ready", "schema_version": current})
