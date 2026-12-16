"""Replay the supplied fixtures/events.jsonl in file order on a fresh database and
check every status and the final document state. This is the reviewers' scenario."""

import json

from tests.conftest import ROOT, bearer, doc_state

# (line, http status, result status) in file order.
EXPECTED = [
    (1, 200, "applied"),             # Alder evt-001 terms-01 r1
    (2, 200, "applied"),             # Birch evt-001 terms-01 r1: same IDs, different company
    (3, 200, "applied"),             # Alder evt-002 terms-01 r3 (finance)
    (4, 200, "stale"),               # Alder evt-003 terms-01 r2 < r3
    (5, 200, "retry"),               # Alder evt-002 again, identical payload
    (6, 200, "duplicate_revision"),  # Alder evt-004: new ID, same r2 content as evt-003
    (7, 200, "applied"),             # Alder evt-005 terms-02 r1
    (8, 200, "applied"),             # Alder evt-006 terms-03 r4 withdraw (tombstone)
    (9, 200, "stale"),               # Alder evt-007 terms-03 r3 upsert: blocked by the tombstone
    (10, 200, "applied"),            # Alder evt-008 terms-04 Cedar (no valid terms line)
    (11, 200, "applied"),            # Alder evt-009 terms-05 Wren (finance)
    (12, 409, "conflict"),           # Alder evt-010 terms-01 r2 "net 61": conflicts with evt-003, though stale
]


def replay(client, tokens):
    results = []
    lines = (ROOT / "fixtures" / "events.jsonl").read_text(encoding="utf-8").splitlines()
    for number, line in enumerate(filter(str.strip, lines), start=1):
        record = json.loads(line)
        response = client.post("/events", headers=bearer(tokens[record["feed"]]), json=record["event"])
        results.append((number, response.status_code, response.json()["status"]))
    return results


def test_fixture_statuses(client, tokens, clean):
    assert replay(client, tokens) == EXPECTED


def test_fixture_final_state(client, tokens, clean, db):
    replay(client, tokens)
    assert doc_state(db, "alder", "terms-01") == (
        3, "active", "Kite Bearings", "finance", "Alder confidential amendment.\nPayment terms: net 45 days.")
    assert doc_state(db, "birch", "terms-01") == (
        1, "active", "Kite Bearings", "operations", "Birch purchase schedule.\nPayment terms: net 90 days.")
    assert doc_state(db, "alder", "terms-02")[:2] == (1, "active")
    assert doc_state(db, "alder", "terms-03") == (4, "withdrawn", None, None, None)
    assert doc_state(db, "alder", "terms-04")[:3] == (1, "active", "Cedar Components")
    assert doc_state(db, "alder", "terms-05")[:4] == (2, "active", "Wren Plastics", "finance")
    # Birch only ever received one document.
    assert db.execute("SELECT count(*) FROM documents WHERE company_id = 'birch'").fetchone()[0] == 1
    # The 409'd event was not recorded.
    assert db.execute("SELECT count(*) FROM events WHERE event_id = 'evt-010'").fetchone()[0] == 0


def test_replaying_twice_changes_nothing(client, tokens, clean, db):
    replay(client, tokens)
    snapshot = db.execute("SELECT * FROM documents ORDER BY company_id, document_id").fetchall()
    second = replay(client, tokens)
    # Every previously recorded event is now a retry; the conflicting one stays 409.
    assert [s for _, _, s in second] == ["retry"] * 11 + ["conflict"]
    assert db.execute("SELECT * FROM documents ORDER BY company_id, document_id").fetchall() == snapshot
