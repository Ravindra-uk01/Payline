"""Revision ordering, duplicate revisions and conflicting revisions."""

import pytest

from tests.conftest import bearer, doc_state, table_counts, upsert


@pytest.fixture
def send(client, tokens, clean):
    def _send(event, token="alder_feed"):
        return client.post("/events", headers=bearer(tokens[token]), json=event)
    return _send


def test_higher_revision_replaces_current_state(send, db):
    send(upsert("e1", "d1", 1, excerpt="v1"))
    assert send(upsert("e2", "d1", 3, excerpt="v3", visibility="finance")).json()["status"] == "applied"
    assert doc_state(db, "alder", "d1") == (3, "active", "Kite Bearings", "finance", "v3")


def test_older_revision_is_recorded_as_stale_and_leaves_state_alone(send, db):
    send(upsert("e1", "d1", 3, excerpt="v3"))
    response = send(upsert("e2", "d1", 2, excerpt="v2"))
    assert response.status_code == 200 and response.json()["status"] == "stale"
    assert doc_state(db, "alder", "d1") == (3, "active", "Kite Bearings", "operations", "v3")
    # ...but the stale event and its revision are recorded:
    assert db.execute("SELECT outcome FROM events WHERE event_id = 'e2'").fetchone()[0] == "stale"
    assert db.execute("SELECT count(*) FROM revisions WHERE revision = 2").fetchone()[0] == 1


def test_new_id_same_revision_same_content_is_duplicate_revision(send, db):
    send(upsert("e1", "d1", 1))
    counts = table_counts(db)
    response = send(upsert("e2", "d1", 1))
    assert response.status_code == 200
    assert response.json()["status"] == "duplicate_revision"
    assert table_counts(db) == {**counts, "events": counts["events"] + 1}  # event recorded, nothing else


def test_new_id_same_revision_different_content_is_409(send, db):
    send(upsert("e1", "d1", 1, excerpt="Payment terms: net 30 days."))
    before = (table_counts(db), doc_state(db, "alder", "d1"))
    response = send(upsert("e2", "d1", 1, excerpt="Payment terms: net 31 days."))
    assert response.status_code == 409
    assert response.json()["reason"] == "revision_reused_with_different_content"
    assert (table_counts(db), doc_state(db, "alder", "d1")) == before


def test_conflicting_revision_is_409_even_when_already_stale(send, db):
    send(upsert("e1", "d1", 3))
    assert send(upsert("e2", "d1", 2, excerpt="net 60")).json()["status"] == "stale"
    response = send(upsert("e3", "d1", 2, excerpt="net 61"))
    assert response.status_code == 409
    assert response.json()["reason"] == "revision_reused_with_different_content"


@pytest.mark.parametrize("field,value", [("supplier", "Other Co"), ("visibility", "finance"), ("excerpt", "changed")])
def test_each_business_field_counts(send, field, value):
    send(upsert("e1", "d1", 1))
    assert send({**upsert("e2", "d1", 1), field: value}).status_code == 409


def test_same_document_id_in_two_companies_is_independent(send, db):
    send(upsert("a1", "terms-01", 5, excerpt="alder"), token="alder_feed")
    # Birch's revision 1 is not stale just because Alder has revision 5 of a same-named document.
    assert send(upsert("b1", "terms-01", 1, excerpt="birch"), token="birch_feed").json()["status"] == "applied"
    assert doc_state(db, "alder", "terms-01")[0] == 5
    assert doc_state(db, "birch", "terms-01")[0] == 1
