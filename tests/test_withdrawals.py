"""Withdrawals leave a tombstone that older revisions cannot undo."""

import pytest

from tests.conftest import bearer, doc_state, upsert, withdraw


@pytest.fixture
def send(client, tokens, clean):
    def _send(event):
        return client.post("/events", headers=bearer(tokens["alder_feed"]), json=event)
    return _send


def test_higher_revision_withdrawal_then_stale_update_stays_withdrawn(send, db):
    # The exact case the exercise asks for (fixture evt-006 / evt-007).
    assert send(withdraw("w1", "d1", 4)).json()["status"] == "applied"
    late = send(upsert("u1", "d1", 3, supplier="Finch Metals"))
    assert late.status_code == 200 and late.json()["status"] == "stale"
    assert doc_state(db, "alder", "d1") == (4, "withdrawn", None, None, None)


def test_withdrawal_removes_content_from_current_state(send, db):
    send(upsert("u1", "d1", 1))
    assert send(withdraw("w1", "d1", 2)).json()["status"] == "applied"
    assert doc_state(db, "alder", "d1") == (2, "withdrawn", None, None, None)


def test_higher_upsert_restores_a_withdrawn_document(send, db):
    send(withdraw("w1", "d1", 4))
    assert send(upsert("u5", "d1", 5, excerpt="restored")).json()["status"] == "applied"
    assert doc_state(db, "alder", "d1") == (5, "active", "Kite Bearings", "operations", "restored")


def test_older_withdrawal_is_stale(send, db):
    send(upsert("u1", "d1", 5))
    assert send(withdraw("w1", "d1", 3)).json()["status"] == "stale"
    assert doc_state(db, "alder", "d1")[1] == "active"


def test_withdrawal_duplicates_and_conflicts(send):
    send(withdraw("w1", "d1", 4))
    assert send(withdraw("w2", "d1", 4)).json()["status"] == "duplicate_revision"
    assert send(withdraw("w1", "d1", 4)).json()["status"] == "retry"
    # An upsert claiming the withdrawal's revision is different content: 409.
    assert send(upsert("u4", "d1", 4)).status_code == 409
