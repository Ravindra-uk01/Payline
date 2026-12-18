"""Apply versioned SQL migrations from ./migrations in order.

Usage:
    uv run python scripts/migrate.py            # apply pending migrations
    uv run python scripts/migrate.py --status   # show applied / pending, change nothing

Connection: MIGRATION_DATABASE_URL (Neon: the DIRECT endpoint, not -pooler),
falling back to DATABASE_URL for local development.

Why direct: the runner holds a session-level advisory lock for its whole run so
two deploys can never migrate at once. Session state like that is not safe
through a transaction-mode pooler (PgBouncer), which is why the app and the
migrations use different connection strings.

Rules:
  * Files are named NNNN_description.sql and applied in version order.
  * Each file runs in its own transaction together with its schema_migrations row,
    so a failed migration leaves nothing half-applied.
  * An applied file must never change: its SHA-256 is recorded and checked.
"""

from __future__ import annotations

import argparse
import hashlib
import os
import re
import sys
import urllib.parse
from pathlib import Path

import psycopg

from envfile import load_dotenv

MIGRATIONS_DIR = Path(__file__).resolve().parent.parent / "migrations"
FILENAME_RE = re.compile(r"^(\d{4})_[a-z0-9_]+\.sql$")
LOCK_ID = 7_120_001  # arbitrary constant shared by every migrator of this app


def discover() -> list[tuple[str, Path]]:
    found = []
    for path in sorted(MIGRATIONS_DIR.iterdir()):
        match = FILENAME_RE.match(path.name)
        if match:
            found.append((match.group(1), path))
        elif path.suffix == ".sql":
            sys.exit(f"Bad migration filename: {path.name} (expected NNNN_description.sql)")
    versions = [v for v, _ in found]
    if len(versions) != len(set(versions)):
        sys.exit("Duplicate migration version numbers found")
    return found


def checksum(path: Path) -> str:
    # Normalise line endings so a Windows checkout (CRLF) and Linux (LF) agree.
    return hashlib.sha256(path.read_bytes().replace(b"\r\n", b"\n")).hexdigest()


def database_url() -> str:
    load_dotenv()
    url = os.environ.get("MIGRATION_DATABASE_URL") or os.environ.get("DATABASE_URL")
    if not url:
        sys.exit(
            "No database URL found. Create .env from .env.example "
            "(cp .env.example .env) or set MIGRATION_DATABASE_URL."
        )
    return url


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--status", action="store_true", help="list migrations without applying")
    args = parser.parse_args()

    migrations = discover()
    url = database_url()
    # Show WHICH database is about to change (host and name only, never credentials).
    parts = urllib.parse.urlsplit(url)
    print(f"Target: {parts.hostname}:{parts.port or 5432}{parts.path}")
    try:
        conn = psycopg.connect(url, autocommit=True, connect_timeout=10)
    except psycopg.OperationalError as exc:
        # Print the error class only: the full message can include the host and user.
        sys.exit(
            f"Could not connect to the database ({type(exc).__name__}). "
            "Locally: is Docker running and did you start it with 'docker compose up -d db'?"
        )
    with conn:
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS schema_migrations (
                version    text        PRIMARY KEY,
                filename   text        NOT NULL,
                checksum   text        NOT NULL,
                applied_at timestamptz NOT NULL DEFAULT now()
            )
            """
        )
        conn.execute("SELECT pg_advisory_lock(%s)", (LOCK_ID,))
        try:
            applied = {
                version: (filename, digest)
                for version, filename, digest in conn.execute(
                    "SELECT version, filename, checksum FROM schema_migrations"
                )
            }
            for version, path in migrations:
                digest = checksum(path)
                if version in applied:
                    if applied[version][1] != digest:
                        sys.exit(f"{path.name} changed after it was applied. Add a new migration instead.")
                    print(f"  applied  {path.name}")
                    continue
                if args.status:
                    print(f"  pending  {path.name}")
                    continue
                with conn.transaction():
                    conn.execute(path.read_text(encoding="utf-8"))
                    conn.execute(
                        "INSERT INTO schema_migrations (version, filename, checksum) VALUES (%s, %s, %s)",
                        (version, path.name, digest),
                    )
                print(f"  APPLIED  {path.name}")
        finally:
            conn.execute("SELECT pg_advisory_unlock(%s)", (LOCK_ID,))
    print("Migrations: status only, nothing changed." if args.status else "Migrations: up to date.")


if __name__ == "__main__":
    main()
