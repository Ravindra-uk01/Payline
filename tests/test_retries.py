"""Same event_id: identical payload is a retry (never reapplied); changed payload is 409."""

import json

import pytest

from tests.conftest import bearer, doc_state, table_counts, upsert


@pytest.fixture
def send(client, tokens, clean):
    def _send(event, token="alder_feed"):
        return client.post("/events", headers=bearer(tokens[token]), json=event)
    return _send


def test_identical_resend_is_a_retry_and_not_reapplied(send, db):
    first = send(upsert("e1", "d1", 1))
    assert first.json()["status"] == "applied"
    counts = table_counts(db)

    again = send(upsert("e1", "d1", 1))
    assert again.status_code == 200
    assert again.json() == {"status": "retry", "original_status": "applied",
                            "event_id": "e1", "document_id": "d1", "revision": 1}
    assert table_counts(db) == counts


def test_key_order_does_not_matter(client, tokens, send):
    send(upsert("e1", "d1", 1))
    reordered = dict(reversed(list(upsert("e1", "d1", 1).items())))
    assert list(reordered) != list(upsert("e1", "d1", 1))
    response = client.post("/events", headers={**bearer(tokens["alder_feed"]), "Content-Type": "application/json"},
                           content=json.dumps(reordered))
    assert response.json()["status"] == "retry"


def test_retry_reports_the_original_outcome(send):
    send(upsert("e1", "d1", 5))
    assert send(upsert("e2", "d1", 3)).json()["status"] == "stale"
    retried = send(upsert("e2", "d1", 3)).json()
    assert retried["status"] == "retry" and retried["original_status"] == "stale"


@pytest.mark.parametrize("change", [
    {"excerpt": "Payment terms: net 99 days."},
    {"revision": 2},
    {"document_id": "d2"},
    {"visibility": "finance"},
])
def test_same_event_id_with_changed_content_is_409(send, db, change):
    send(upsert("e1", "d1", 1))
    before = (table_counts(db), doc_state(db, "alder", "d1"))

    response = send({**upsert("e1", "d1", 1), **change})
    assert response.status_code == 409
    assert response.json()["status"] == "conflict"
    assert response.json()["reason"] == "event_id_reused_with_different_payload"
    assert (table_counts(db), doc_state(db, "alder", "d1")) == before


def test_rejected_event_stays_rejected_on_resend(send, db):
    send(upsert("e1", "d1", 2, excerpt="Payment terms: net 60 days."))
    conflicting = upsert("e2", "d1", 2, excerpt="Payment terms: net 61 days.")
    assert send(conflicting).status_code == 409
    assert send(conflicting).status_code == 409   # a 409 was never recorded, so it is never a "retry"
    assert db.execute("SELECT count(*) FROM events WHERE event_id = 'e2'").fetchone()[0] == 0


def test_event_ids_are_scoped_per_company(send, db):
    # Alder and Birch both send evt-001 with different content: both are new events.
    assert send(upsert("evt-001", "terms-01", 1, excerpt="Alder"), token="alder_feed").json()["status"] == "applied"
    assert send(upsert("evt-001", "terms-01", 1, excerpt="Birch"), token="birch_feed").json()["status"] == "applied"
    assert doc_state(db, "alder", "terms-01")[4] == "Alder"
    assert doc_state(db, "birch", "terms-01")[4] == "Birch"
