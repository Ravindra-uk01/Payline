"""Wrong-company and wrong-role isolation. Nothing restricted or foreign may leak,
not in responses and not in logs, and "hidden" must look exactly like "absent"."""

import logging

import pytest

from tests.conftest import bearer, upsert

Q = "What are the payment terms?"


@pytest.fixture
def seeded(client, tokens, clean):
    def send(event, feed):
        assert client.post("/events", headers=bearer(tokens[feed]), json=event).status_code == 200

    # Same supplier name and document ID in both companies, different terms.
    send(upsert("evt-1", "terms-01", 1, excerpt="ALDER-ONLY text.\nPayment terms: net 30 days."), "alder_feed")
    send(upsert("evt-1", "terms-01", 1, excerpt="BIRCH-ONLY text.\nPayment terms: net 90 days."), "birch_feed")
    # A Finance-only supplier at Alder.
    send(upsert("evt-2", "terms-09", 1, supplier="Secret Supplies", visibility="finance",
                excerpt="FINANCE-ONLY text.\nPayment terms: net 15 days."), "alder_feed")

    def ask(reader, supplier):
        return client.post("/answers", headers=bearer(tokens[reader]), json={"supplier": supplier, "question": Q})
    return ask


@pytest.mark.parametrize("reader,expected_days", [
    ("alder_operations", 30), ("alder_finance", 30), ("birch_operations", 90), ("birch_finance", 90)])
def test_each_company_sees_only_its_own_documents(seeded, reader, expected_days):
    response = seeded(reader, "Kite Bearings")
    body = response.json()
    assert body["net_days"] == expected_days
    assert len(body["citations"]) == 1
    other = "BIRCH" if reader.startswith("alder") else "ALDER"
    assert other not in response.text


def test_birch_cannot_see_alder_only_supplier(seeded):
    for reader in ("birch_operations", "birch_finance"):
        assert seeded(reader, "Secret Supplies").json()["status"] == "insufficient_evidence"


def test_operations_cannot_see_finance_evidence(seeded):
    response = seeded("alder_operations", "Secret Supplies")
    assert response.json()["status"] == "insufficient_evidence"
    assert "FINANCE-ONLY" not in response.text and "15" not in response.text and "terms-09" not in response.text
    assert seeded("alder_finance", "Secret Supplies").json()["net_days"] == 15


def test_hidden_evidence_is_indistinguishable_from_an_absent_supplier(seeded):
    hidden = seeded("alder_operations", "Secret Supplies")
    absent = seeded("alder_operations", "Nobody Ltd")
    assert hidden.status_code == absent.status_code == 200
    strip_name = lambda body: {k: v for k, v in body.items() if k != "supplier"}  # noqa: E731
    assert strip_name(hidden.json()) == strip_name(absent.json())
    assert hidden.headers.keys() == absent.headers.keys()


def test_company_cannot_be_chosen_in_the_body(seeded, client, tokens):
    response = client.post("/answers", headers=bearer(tokens["alder_operations"]),
                           json={"supplier": "Kite Bearings", "question": Q, "company": "birch"})
    assert response.status_code == 422


def test_feeds_cannot_read_answers(seeded, client, tokens):
    response = client.post("/answers", headers=bearer(tokens["alder_feed"]),
                           json={"supplier": "Kite Bearings", "question": Q})
    assert response.status_code == 403


def test_evidence_never_appears_in_logs(seeded, caplog):
    caplog.set_level(logging.DEBUG)
    seeded("alder_finance", "Secret Supplies")
    seeded("alder_operations", "Secret Supplies")
    seeded("birch_finance", "Kite Bearings")
    logged = "\n".join(str(getattr(r, "fields", "")) + r.getMessage() for r in caplog.records)
    assert "question answered" in logged
    for secret in ("FINANCE-ONLY", "ALDER-ONLY", "BIRCH-ONLY", "Payment terms", "Secret Supplies"):
        assert secret not in logged, secret
