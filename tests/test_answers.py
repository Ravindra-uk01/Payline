"""/answers rules: matching, evidence lines, agreement/conflict, no fallback, withdrawals."""

import pytest

from app.services.answer_service import supporting_lines
from tests.conftest import bearer, upsert, withdraw

Q = "What are the payment terms?"


@pytest.fixture
def world(client, tokens, clean):
    """send(event) ingests as Alder's feed; ask(supplier, ...) asks as a reader."""
    class World:
        def send(self, event, feed="alder_feed"):
            response = client.post("/events", headers=bearer(tokens[feed]), json=event)
            assert response.status_code == 200, response.text
            return response.json()["status"]

        def ask(self, supplier="Kite Bearings", reader="alder_finance", question=Q):
            return client.post("/answers", headers=bearer(tokens[reader]),
                               json={"supplier": supplier, "question": question})
    return World()


def terms(n):
    return f"Some schedule text.\nPayment terms: net {n} days.\nMore text."


# --- Evidence line parsing -------------------------------------------------

@pytest.mark.parametrize("excerpt,expected", [
    ("Payment terms: net 30 days.", [("Payment terms: net 30 days.", 30)]),
    ("Intro.\nPayment terms: net 7 days.\nOutro.", [("Payment terms: net 7 days.", 7)]),
    ("Intro.\r\nPayment terms: net 7 days.\r\n", [("Payment terms: net 7 days.", 7)]),   # CRLF
    ("Payment terms: net 30 days.\nPayment terms: net 45 days.",
     [("Payment terms: net 30 days.", 30), ("Payment terms: net 45 days.", 45)]),
    ("Payment terms: net 0 days.", []),           # not positive
    ("Payment terms: net 030 days.", []),         # leading zero: not the canonical form
    ("Payment terms: net -5 days.", []),
    ("Payment terms: net 30 days", []),           # missing final period
    ("payment terms: net 30 days.", []),          # case-sensitive
    ("Payment terms: net 30 days. Approved.", []),  # must be the whole line
    ("Note: Payment terms: net 30 days.", []),
    (" Payment terms: net 30 days.", []),         # leading space
    ("Payment terms: net thirty days.", []),
    ("Payment terms will be confirmed later.", []),
    ("A review was requested 10 days ago. Payment terms will be confirmed later.", []),
    ("", []),
])
def test_supporting_lines(excerpt, expected):
    assert supporting_lines(excerpt) == expected


# --- Question and supplier matching -----------------------------------------

def test_question_ignores_case_and_surrounding_whitespace(world):
    world.send(upsert("e1", "d1", 1, excerpt=terms(30)))
    for question in [Q, "  what are the payment terms?  ", "WHAT ARE THE PAYMENT TERMS?", "\tWhat Are The Payment Terms?\n"]:
        response = world.ask(question=question)
        assert response.status_code == 200 and response.json()["net_days"] == 30, question


@pytest.mark.parametrize("question", ["What are the payment terms", "What are the  payment terms?",
                                      "When is payment due?", "What are the delivery terms?"])
def test_other_questions_are_rejected_with_400(world, question):
    response = world.ask(question=question)
    assert response.status_code == 400
    assert response.json() == {"status": "rejected", "reason": "unsupported_question",
                               "supported_questions": [Q]}


def test_supplier_match_is_case_insensitive_and_trimmed(world):
    world.send(upsert("e1", "d1", 1, supplier="Kite Bearings", excerpt=terms(30)))
    for name in ["Kite Bearings", "kite bearings", "  KITE BEARINGS  "]:
        body = world.ask(supplier=name).json()
        assert body["status"] == "answered" and body["supplier"] == name.strip()


@pytest.mark.parametrize("name", ["Kite", "Kite Bearings Ltd", "KiteBearings", "Kite  Bearings"])
def test_supplier_match_is_exact_not_partial(world, name):
    world.send(upsert("e1", "d1", 1, supplier="Kite Bearings", excerpt=terms(30)))
    assert world.ask(supplier=name).json()["status"] == "insufficient_evidence"


@pytest.mark.parametrize("body", [
    {"supplier": "Kite Bearings"},
    {"question": Q},
    {"supplier": "", "question": Q},
    {"supplier": "   ", "question": Q},
    {"supplier": 42, "question": Q},
    {"supplier": "Kite Bearings", "question": Q, "company": "birch"},
    {"supplier": "Kite Bearings", "question": Q, "role": "finance"},
])
def test_invalid_requests_get_422(client, tokens, clean, body):
    response = client.post("/answers", headers=bearer(tokens["alder_operations"]), json=body)
    assert response.status_code == 422
    assert response.json()["reason"] == "invalid_request"


# --- Outcomes ---------------------------------------------------------------

def test_all_agreeing_lines_give_an_answer_with_every_citation(world):
    world.send(upsert("e1", "d1", 1, excerpt=terms(30)))
    world.send(upsert("e2", "d2", 4, excerpt=terms(30)))
    assert world.ask().json() == {
        "status": "answered", "supplier": "Kite Bearings", "net_days": 30,
        "citations": [
            {"document_id": "d1", "revision": 1, "line": "Payment terms: net 30 days."},
            {"document_id": "d2", "revision": 4, "line": "Payment terms: net 30 days."},
        ],
    }


def test_disagreeing_lines_give_conflicting_evidence_without_a_value(world):
    world.send(upsert("e1", "d1", 1, excerpt=terms(30)))
    world.send(upsert("e2", "d2", 1, excerpt=terms(60)))
    body = world.ask().json()
    assert body["status"] == "conflicting_evidence"
    assert body["net_days"] is None
    assert [c["line"] for c in body["citations"]] == ["Payment terms: net 30 days.", "Payment terms: net 60 days."]


def test_disagreement_inside_one_document_is_also_a_conflict(world):
    world.send(upsert("e1", "d1", 1, excerpt="Payment terms: net 30 days.\nPayment terms: net 45 days."))
    assert world.ask().json()["status"] == "conflicting_evidence"


def test_no_supporting_line_is_insufficient_evidence(world):
    world.send(upsert("e1", "d1", 1, excerpt="Payment terms will be confirmed later."))
    assert world.ask().json() == {"status": "insufficient_evidence", "supplier": "Kite Bearings",
                                  "net_days": None, "citations": []}


def test_newer_revision_replaces_only_its_own_document(world):
    world.send(upsert("a1", "doc-a", 1, excerpt=terms(30)))
    world.send(upsert("b1", "doc-b", 1, excerpt=terms(30)))
    assert world.ask().json()["status"] == "answered"

    world.send(upsert("a2", "doc-a", 2, excerpt=terms(45)))   # doc-a moves on; doc-b still says 30
    body = world.ask().json()
    assert body["status"] == "conflicting_evidence"
    assert {(c["document_id"], c["revision"]) for c in body["citations"]} == {("doc-a", 2), ("doc-b", 1)}

    world.send(withdraw("a3", "doc-a", 3))                     # doc-a withdrawn: only doc-b remains
    assert world.ask().json()["citations"] == [
        {"document_id": "doc-b", "revision": 1, "line": "Payment terms: net 30 days."}]


# --- No fallback to older revisions ----------------------------------------

def test_hidden_latest_revision_does_not_fall_back_to_an_older_one(world):
    # r1 is visible to Operations, but the LATEST revision (r2) is Finance-only.
    world.send(upsert("e1", "d1", 1, visibility="operations", excerpt=terms(30)))
    world.send(upsert("e2", "d1", 2, visibility="finance", excerpt=terms(45)))
    ops = world.ask(reader="alder_operations").json()
    assert ops == {"status": "insufficient_evidence", "supplier": "Kite Bearings", "net_days": None, "citations": []}
    assert world.ask(reader="alder_finance").json()["net_days"] == 45


def test_withdrawn_document_never_contributes_even_with_older_revisions(world):
    world.send(upsert("e1", "d1", 1, excerpt=terms(30)))
    world.send(withdraw("e2", "d1", 2))
    for reader in ("alder_operations", "alder_finance"):
        assert world.ask(reader=reader).json()["status"] == "insufficient_evidence"


def test_restored_document_contributes_again(world):
    world.send(upsert("e1", "d1", 1, excerpt=terms(30)))
    world.send(withdraw("e2", "d1", 2))
    world.send(upsert("e3", "d1", 3, excerpt=terms(60)))
    body = world.ask().json()
    assert body["net_days"] == 60 and body["citations"][0]["revision"] == 3
