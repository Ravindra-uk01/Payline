"""Concurrency against a REAL server process and REAL Postgres connections (no mocks).

Part 1: scenarios from fixtures/concurrency_events.jsonl, each fired as simultaneous
        HTTP requests; the server runs them in parallel transactions on separate
        pooled connections. We check statuses AND the final database state.

Part 2: deterministic lock tests. A separate raw Postgres connection holds a lock
        inside an open transaction; we prove the API request WAITS for it (visible in
        pg_stat_activity), and then reacts correctly to a commit or a rollback.
        This shows the race guarantee doesn't depend on lucky timing.
"""

import json
import os
import random
import socket
import subprocess
import sys
import threading
import time
import urllib.request

import psycopg
import pytest

from tests.conftest import APP_DATABASE_URL, ROOT, TEST_DATABASE_URL, doc_state

sys.path.insert(0, str(ROOT / "scripts"))
from concurrency_demo import check, fire_together, load_scenarios  # noqa: E402
from replay_events import post  # noqa: E402

SCENARIOS = load_scenarios(ROOT / "fixtures" / "concurrency_events.jsonl")


@pytest.fixture(scope="module")
def server():
    """Start uvicorn in a subprocess against the test database; yield its base URL."""
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        port = s.getsockname()[1]
    env = {**os.environ, "DATABASE_URL": APP_DATABASE_URL, "DB_POOL_MAX_SIZE": "25", "LOG_LEVEL": "WARNING"}
    process = subprocess.Popen(
        [sys.executable, "-m", "uvicorn", "app.main:app", "--host", "127.0.0.1", "--port", str(port)],
        cwd=ROOT, env=env, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
    )
    base = f"http://127.0.0.1:{port}"
    for _ in range(100):
        try:
            with urllib.request.urlopen(base + "/readyz", timeout=1) as r:
                if r.status == 200:
                    break
        except OSError:
            time.sleep(0.1)
    else:
        process.kill()
        pytest.fail("API server did not become ready")
    yield base
    process.terminate()
    process.wait(timeout=10)


@pytest.fixture
def feeds(tokens, clean):
    return {"alder_feed": tokens["alder_feed"], "birch_feed": tokens["birch_feed"]}


# --- Part 1: simultaneous requests ------------------------------------------

@pytest.mark.parametrize("scenario", list(SCENARIOS))
def test_scenario(server, feeds, db, scenario):
    results = fire_together(server + "/events", feeds, SCENARIOS[scenario])
    statuses = [(r["event"]["event_id"], code, status) for r, code, status in results]
    print(f"\n{scenario}: {statuses}")  # visible with pytest -s

    assert all(code in (200, 409) for _, code, _ in statuses), statuses
    assert check(scenario, results) == [], statuses

    final = {
        "revision_race": [("alder", "race-doc", 20, "active")],
        "retry_storm": [("alder", "storm-doc", 1, "active")],
        "event_id_conflict": [("alder", "idc-doc", 1, "active")],
        "duplicate_revision": [("alder", "dup-doc", 1, "active")],
        "revision_conflict": [("alder", "rcon-doc", 2, "active")],
        "withdraw_race": [("alder", "wd-doc", 10, "withdrawn")],
        "two_companies": [("alder", "shared-doc", 5, "active"), ("birch", "shared-doc", 5, "active")],
    }[scenario]
    for company, document_id, revision, state in final:
        assert doc_state(db, company, document_id)[:2] == (revision, state)

    # Exactly one events row per accepted event_id per company; 409s left nothing behind.
    accepted = {(r["feed"], r["event"]["event_id"]) for r, code, _ in results if code == 200}
    assert db.execute("SELECT count(*) FROM events").fetchone()[0] == len(accepted)


def test_two_companies_never_mix_content(server, feeds, db):
    fire_together(server + "/events", feeds, SCENARIOS["two_companies"])
    assert doc_state(db, "alder", "shared-doc")[4].startswith("Alder 5.")
    assert doc_state(db, "birch", "shared-doc")[4].startswith("Birch 5.")


@pytest.mark.parametrize("round_number", range(5))
def test_highest_revision_always_wins(server, feeds, db, round_number):
    """Repeated randomised races: 30 revisions plus resends, shuffled, all at once."""
    revisions = list(range(1, 31))
    records = [{"feed": "alder_feed", "event": {
        "event_id": f"hr-{round_number}-{r}", "document_id": f"hr-doc-{round_number}", "revision": r,
        "operation": "upsert", "supplier": "Race Supplies", "visibility": "operations",
        "excerpt": f"Payment terms: net {r} days."}} for r in revisions]
    records += random.sample(records, 10)  # duplicate deliveries racing their originals
    random.shuffle(records)

    results = fire_together(server + "/events", feeds, records)
    assert {status for _, _, status in results} <= {"applied", "stale", "retry"}
    assert doc_state(db, "alder", f"hr-doc-{round_number}")[:2] == (30, "active")
    # Every event_id recorded exactly once, whatever the interleaving.
    assert db.execute("SELECT count(*) FROM events WHERE document_id = %s",
                      (f"hr-doc-{round_number}",)).fetchone()[0] == 30


# --- Part 2: deterministic lock waits ----------------------------------------

def _start_request(server, token, event):
    """POST in a background thread; returns (thread, result dict)."""
    result = {}

    def run():
        result["status"], result["body"] = post(server + "/events", token, event, timeout=30)

    thread = threading.Thread(target=run)
    thread.start()
    return thread, result


def _wait_until_blocked(db, statement_prefix, timeout=10.0):
    """True once a backend is waiting on a lock while running the given statement."""
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        waiting = db.execute(
            "SELECT count(*) FROM pg_stat_activity WHERE datname = current_database() "
            "AND wait_event_type = 'Lock' AND query ILIKE %s", (f"%{statement_prefix}%",),
        ).fetchone()[0]
        if waiting:
            return True
        time.sleep(0.05)
    return False


def _event(event_id, revision, n):
    return {"event_id": event_id, "document_id": "lock-doc", "revision": revision, "operation": "upsert",
            "supplier": "Lock Supplies", "visibility": "operations", "excerpt": f"Payment terms: net {n} days."}


@pytest.mark.parametrize("other_commits", [True, False])
def test_same_event_id_waits_for_the_other_transaction(server, feeds, db, other_commits):
    with psycopg.connect(TEST_DATABASE_URL) as other:  # a separate connection, transaction left open
        other.execute(
            "INSERT INTO events (company_id, event_id, payload_hash, payload, document_id, revision, operation, outcome) "
            "VALUES ('alder', 'lock-evt', 'a-different-payload', '{}', 'lock-doc', 1, 'upsert', 'applied')")

        thread, result = _start_request(server, feeds["alder_feed"], _event("lock-evt", 1, 30))
        assert _wait_until_blocked(db, "INSERT INTO events"), "request should wait on the open transaction"
        assert thread.is_alive()

        other.commit() if other_commits else other.rollback()
    thread.join(timeout=30)

    if other_commits:   # it now sees the committed event with a different payload
        assert (result["status"], result["body"]["reason"]) == (409, "event_id_reused_with_different_payload")
    else:               # the other transaction vanished, so this one goes ahead
        assert (result["status"], result["body"]["status"]) == (200, "applied")


@pytest.mark.parametrize("other_commits", [True, False])
def test_document_update_waits_and_never_moves_backwards(server, feeds, db, other_commits):
    first = post(server + "/events", feeds["alder_feed"], _event("lock-r1", 1, 10), timeout=10)
    assert first[1]["status"] == "applied"

    with psycopg.connect(TEST_DATABASE_URL) as other:
        # Another writer has moved the document to revision 50 but not committed yet.
        other.execute("UPDATE documents SET revision = 50, excerpt = 'Payment terms: net 50 days.' "
                      "WHERE company_id = 'alder' AND document_id = 'lock-doc'")

        thread, result = _start_request(server, feeds["alder_feed"], _event("lock-r30", 30, 30))
        assert _wait_until_blocked(db, "INSERT INTO documents"), "request should wait for the row lock"
        assert thread.is_alive()

        other.commit() if other_commits else other.rollback()
    thread.join(timeout=30)

    if other_commits:   # re-checked against revision 50: 30 is older, so stale, and 50 stays
        assert result["body"]["status"] == "stale"
        assert doc_state(db, "alder", "lock-doc")[0] == 50
    else:               # back to revision 1, so 30 is newer and applies
        assert result["body"]["status"] == "applied"
        assert doc_state(db, "alder", "lock-doc")[0] == 30
