"""After a database error nothing is half-written, and resending the event is safe.

A real Postgres trigger makes the document update fail mid-transaction (after the
event and revision rows were inserted), which is the worst place for a failure.
"""

import pytest

from tests.conftest import bearer, doc_state, table_counts, upsert


@pytest.fixture
def failing_document_writes(db):
    db.execute("""
        CREATE FUNCTION test_fail_document_write() RETURNS trigger LANGUAGE plpgsql AS $$
        BEGIN RAISE EXCEPTION 'simulated database failure'; END $$;
        CREATE TRIGGER test_fail_document_write BEFORE INSERT OR UPDATE ON documents
            FOR EACH ROW EXECUTE FUNCTION test_fail_document_write();
    """)
    yield
    db.execute("DROP TRIGGER IF EXISTS test_fail_document_write ON documents;"
               "DROP FUNCTION IF EXISTS test_fail_document_write();")


def test_failure_rolls_back_everything_and_resend_applies(client, tokens, clean, db, failing_document_writes):
    event = upsert("e1", "d1", 1)
    headers = bearer(tokens["alder_feed"])

    failed = client.post("/events", headers=headers, json=event)
    assert failed.status_code == 500
    assert failed.json() == {"status": "error", "reason": "internal_error", "retryable": True}
    # Event and revision rows were inserted before the failure; both were rolled back.
    assert table_counts(db) == {"events": 0, "revisions": 0, "documents": 0}

    db.execute("DROP TRIGGER test_fail_document_write ON documents")  # the "database recovers"
    retried = client.post("/events", headers=headers, json=event)
    assert retried.json()["status"] == "applied"      # applied, not "retry": the failed attempt left nothing
    assert doc_state(db, "alder", "d1")[0] == 1
