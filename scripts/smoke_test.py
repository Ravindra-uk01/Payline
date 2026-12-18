"""Smoke-check a running Payline deployment, and prove it reads the expected database.

Usage:
    uv run python scripts/smoke_test.py --base-url https://<your-app>.onrender.com
    uv run python scripts/smoke_test.py --base-url http://localhost:8000

Checks (read-only: nothing is ingested):
  1. GET  /healthz                       -> 200
  2. GET  /readyz                        -> 200, schema at the latest migration in this checkout
  3. GET  /whoami (alder_operations)     -> the credential resolves to alder / operations
  4. POST /answers without a token       -> 401
  5. POST /answers (alder_operations)    -> 200 with the documented response shape
  6. Database cross-check (if DATABASE_URL or MIGRATION_DATABASE_URL is set):
     the script connects to that database DIRECTLY, reads the same rows the API
     should have used, and confirms every citation the API returned exists there
     with the same revision and line, and that the database's schema version matches.
     If the API and this database agree, the deployed app is reading this database.

To check against Neon:  set -a; source .env.neon; set +a   then run the script.
Only the database host is printed, never the user or password. Tokens are never printed.
Exit code 0 when every check passes, 1 otherwise.
"""

from __future__ import annotations

import argparse
import json
import os
import re
import sys
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

from envfile import PROJECT_ROOT, checked_base_url, load_dotenv
from replay_events import post

READER = "alder_operations"
SUPPLIER = "Kite Bearings"
QUESTION = "What are the payment terms?"


def get(url: str, token: str | None = None) -> tuple[int, dict | str]:
    request = urllib.request.Request(url, headers={"Authorization": f"Bearer {token}"} if token else {})
    try:
        with urllib.request.urlopen(request, timeout=30) as response:
            status, raw = response.status, response.read()
    except urllib.error.HTTPError as exc:
        status, raw = exc.code, exc.read()
    try:
        return status, json.loads(raw)
    except ValueError:
        return status, raw.decode("utf-8", "replace")[:200]


def latest_migration() -> str:
    versions = [m.group(1) for p in (PROJECT_ROOT / "migrations").glob("*.sql")
                if (m := re.match(r"^(\d{4})_", p.name))]
    return max(versions)


class Checks:
    def __init__(self):
        self.failed = 0

    def report(self, name: str, ok: bool, detail: str = "") -> bool:
        print(f"  [{'PASS' if ok else 'FAIL'}] {name}" + (f"  ({detail})" if detail else ""))
        self.failed += 0 if ok else 1
        return ok


def database_cross_check(checks: Checks, answer: dict, schema_version: str | None) -> None:
    url = os.environ.get("DATABASE_URL") or os.environ.get("MIGRATION_DATABASE_URL")
    if not url:
        print("  [SKIP] database cross-check (set DATABASE_URL to the database the app should use)")
        return
    import psycopg

    host = urllib.parse.urlsplit(url).hostname or "?"
    try:
        conn = psycopg.connect(url, connect_timeout=15, prepare_threshold=None)
    except psycopg.OperationalError as exc:
        checks.report("connect to database directly", False, type(exc).__name__)
        return
    with conn:
        server_version = conn.execute("SHOW server_version").fetchone()[0]
        checks.report("connect to database directly", True, f"host={host}, Postgres {server_version}")

        db_version = conn.execute("SELECT max(version) FROM schema_migrations").fetchone()[0]
        checks.report("API and database report the same schema version",
                      db_version == schema_version, f"api={schema_version}, db={db_version}")

        rows = conn.execute(
            "SELECT document_id, revision, excerpt FROM documents WHERE company_id = 'alder' "
            "AND state = 'active' AND visibility = 'operations' AND lower(btrim(supplier)) = lower(%s)",
            (SUPPLIER,),
        ).fetchall()
        in_db = {(d, r): (e or "").replace("\r\n", "\n").split("\n") for d, r, e in rows}
        citations = answer.get("citations", [])
        matched = all((c["document_id"], c["revision"]) in in_db and c["line"] in in_db[(c["document_id"], c["revision"])]
                      for c in citations)
        checks.report("every API citation exists in this database (same document, revision, line)", matched,
                      f"{len(citations)} citation(s), {len(rows)} visible document(s) in db")
        if not citations and not rows:
            print("         note: no data yet; replay the fixtures to make this check meaningful")


def main() -> None:
    parser = argparse.ArgumentParser(description="Smoke-check a Payline deployment.")
    parser.add_argument("--base-url", required=True)
    parser.add_argument("--credentials", type=Path, default=PROJECT_ROOT / "credentials.local.env")
    args = parser.parse_args()

    load_dotenv(args.credentials)
    base = checked_base_url(args.base_url)
    token = os.environ.get(f"PAYLINE_TOKEN_{READER.upper()}")
    if not token:
        sys.exit(f"No token for {READER}. Generate credentials against this database first.")

    print(f"Smoke test: {base}")
    checks = Checks()

    status, body = get(base + "/healthz")
    checks.report("GET /healthz", status == 200, f"HTTP {status}")

    status, body = get(base + "/readyz")
    expected = latest_migration()
    schema_version = body.get("schema_version") if isinstance(body, dict) else None
    checks.report("GET /readyz (app can query its database)", status == 200 and schema_version == expected,
                  f"HTTP {status}, schema={schema_version}, expected={expected}")

    status, body = get(base + "/whoami", token)
    checks.report("GET /whoami resolves the credential", status == 200 and body == {
        "identity": READER, "company": "alder", "role": "operations"}, f"HTTP {status}")

    status, _ = post(base + "/answers", "pl_invalid_smoke_token", {"supplier": SUPPLIER, "question": QUESTION}, 30)
    checks.report("POST /answers rejects an invalid token", status == 401, f"HTTP {status}")

    status, answer = post(base + "/answers", token, {"supplier": SUPPLIER, "question": QUESTION}, 30)
    shape_ok = (status == 200 and isinstance(answer, dict)
                and set(answer) == {"status", "supplier", "net_days", "citations"})
    checks.report("POST /answers returns the documented shape", shape_ok,
                  f"HTTP {status}, status={answer.get('status') if isinstance(answer, dict) else '?'}")

    if shape_ok:
        database_cross_check(checks, answer, schema_version)

    print("Smoke test " + ("PASSED" if not checks.failed else f"FAILED ({checks.failed} check(s))"))
    sys.exit(1 if checks.failed else 0)


if __name__ == "__main__":
    main()
