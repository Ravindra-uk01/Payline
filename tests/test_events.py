"""Input validation: malformed input gets a 4xx and never changes state."""

import json

import pytest

from tests.conftest import bearer, table_counts, upsert, withdraw


@pytest.fixture
def feed(client, tokens, clean):
    def send(body, raw=False, token="alder_feed"):
        headers = {**bearer(tokens[token]), "Content-Type": "application/json"}
        content = body if raw else json.dumps(body)
        return client.post("/events", headers=headers, content=content)
    return send


def test_valid_upsert_is_applied(feed, db):
    response = feed(upsert("e1", "d1", 1))
    assert response.status_code == 200
    assert response.json() == {"status": "applied", "event_id": "e1", "document_id": "d1", "revision": 1}
    assert table_counts(db) == {"events": 1, "revisions": 1, "documents": 1}


@pytest.mark.parametrize("raw,reason", [
    ("", "invalid_json"),
    ("{not json", "invalid_json"),
    ('{"revision": NaN}', "invalid_json"),
    ("[]", "body_must_be_one_json_object"),
    ('"just a string"', "body_must_be_one_json_object"),
    (json.dumps([upsert("e1", "d1", 1)]), "body_must_be_one_json_object"),  # a batch is not allowed
])
def test_unparseable_bodies_get_400(feed, db, raw, reason):
    response = feed(raw, raw=True)
    assert response.status_code == 400
    assert response.json() == {"status": "rejected", "reason": reason}
    assert table_counts(db) == {"events": 0, "revisions": 0, "documents": 0}


def _without(event, key):
    return {k: v for k, v in event.items() if k != key}


INVALID_EVENTS = {
    "missing event_id": _without(upsert("e1", "d1", 1), "event_id"),
    "empty event_id": upsert("", "d1", 1),
    "blank event_id": upsert("   ", "d1", 1),
    "empty document_id": upsert("e1", "", 1),
    "numeric event_id": {**upsert("e1", "d1", 1), "event_id": 7},
    "revision zero": upsert("e1", "d1", 0),
    "revision negative": upsert("e1", "d1", -3),
    "revision as string": upsert("e1", "d1", "2"),
    "revision as float": upsert("e1", "d1", 2.0),
    "revision as bool": upsert("e1", "d1", True),
    "revision too large": upsert("e1", "d1", 2**63),
    "unknown operation": {**upsert("e1", "d1", 1), "operation": "delete"},
    "upsert missing supplier": _without(upsert("e1", "d1", 1), "supplier"),
    "upsert missing excerpt": _without(upsert("e1", "d1", 1), "excerpt"),
    "upsert null visibility": {**upsert("e1", "d1", 1), "visibility": None},
    "blank supplier": upsert("e1", "d1", 1, supplier="  "),
    "bad visibility": upsert("e1", "d1", 1, visibility="public"),
    "withdraw with supplier": {**withdraw("e1", "d1", 2), "supplier": "Kite Bearings"},
    "withdraw with null excerpt": {**withdraw("e1", "d1", 2), "excerpt": None},
    "unknown field": {**upsert("e1", "d1", 1), "priority": "high"},
    "company in body": {**upsert("e1", "d1", 1), "company": "birch"},
    "NUL character": upsert("e1", "d1", 1, excerpt="bad\x00byte"),
}


@pytest.mark.parametrize("name", INVALID_EVENTS)
def test_invalid_events_get_422_and_change_nothing(feed, db, name):
    response = feed(INVALID_EVENTS[name])
    assert response.status_code == 422, name
    body = response.json()
    assert body["status"] == "rejected" and body["reason"] == "invalid_event"
    assert body["errors"] and all({"field", "message"} <= e.keys() for e in body["errors"])
    assert table_counts(db) == {"events": 0, "revisions": 0, "documents": 0}


def test_rejected_values_are_not_echoed_back(feed):
    response = feed(upsert("e1", "d1", 1, visibility="TOP-SECRET-VALUE"))
    assert response.status_code == 422
    assert "TOP-SECRET-VALUE" not in response.text


def test_invalid_event_does_not_disturb_existing_document(feed, db):
    feed(upsert("e1", "d1", 1))
    before = table_counts(db)
    feed({**upsert("e2", "d1", 5), "visibility": "nobody"})
    assert table_counts(db) == before
    assert db.execute("SELECT revision FROM documents WHERE document_id = 'd1'").fetchone()[0] == 1
