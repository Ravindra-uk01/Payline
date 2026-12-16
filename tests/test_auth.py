"""Authentication and role checks. Company and role come only from the credential."""

import logging

import pytest

from tests.conftest import bearer


@pytest.mark.parametrize("headers", [
    {},                                          # no header
    {"Authorization": "Bearer"},                 # scheme but no token
    {"Authorization": "Bearer   "},              # blank token
    {"Authorization": "Basic dXNlcjpwYXNz"},     # wrong scheme
    {"Authorization": "Bearer pl_not_a_real_token"},  # unknown token
])
def test_bad_or_missing_tokens_get_401(client, tokens, headers):
    for method, path in (("post", "/events"), ("post", "/answers"), ("get", "/whoami")):
        response = getattr(client, method)(path, headers=headers)
        assert response.status_code == 401, (path, headers)
        assert response.json() == {"detail": "missing_or_invalid_token"}
        assert response.headers["www-authenticate"] == "Bearer"


@pytest.mark.parametrize("identity", ["alder_operations", "alder_finance", "birch_operations", "birch_finance"])
def test_readers_cannot_ingest_events(client, tokens, identity):
    response = client.post("/events", headers=bearer(tokens[identity]), json={})
    assert response.status_code == 403
    assert response.json() == {"detail": "feed_credential_required"}


@pytest.mark.parametrize("identity", ["alder_feed", "birch_feed"])
def test_feeds_cannot_ask_questions(client, tokens, identity):
    response = client.post("/answers", headers=bearer(tokens[identity]), json={})
    assert response.status_code == 403
    assert response.json() == {"detail": "reader_credential_required"}


def test_allowed_roles_pass_authorisation(client, tokens):
    # Past auth, an empty event fails validation (422), proving the feed was authorised.
    assert client.post("/events", headers=bearer(tokens["alder_feed"]), json={}).status_code == 422
    # /answers is a stub until Phase 3: 501 here means "authorised, not built yet".
    assert client.post("/answers", headers=bearer(tokens["birch_finance"]), json={}).status_code == 501


@pytest.mark.parametrize("identity,company,role", [
    ("alder_feed", "alder", "feed"),
    ("alder_operations", "alder", "operations"),
    ("birch_finance", "birch", "finance"),
])
def test_company_and_role_come_from_the_credential(client, tokens, identity, company, role):
    response = client.get("/whoami", headers=bearer(tokens[identity]))
    assert response.status_code == 200
    assert response.json() == {"identity": identity, "company": company, "role": role}


def test_database_stores_only_token_hashes(db, tokens):
    stored = [row[0] for row in db.execute("SELECT token_hash FROM credentials")]
    for token in tokens.values():
        assert token not in stored
        assert all(len(h) == 64 for h in stored)  # SHA-256 hex


def test_tokens_never_appear_in_logs(client, tokens, caplog):
    caplog.set_level(logging.INFO)
    token = tokens["alder_feed"]
    client.post("/events", headers=bearer(token), json={"excerpt": "SECRET-EXCERPT"})
    client.get("/whoami", headers=bearer("pl_wrong_token_value"))
    logged = "\n".join(str(getattr(r, "fields", "")) + r.getMessage() for r in caplog.records)
    assert "request" in logged and "alder_feed" in logged   # we do log who called...
    assert token not in logged                               # ...but never the token,
    assert "pl_wrong_token_value" not in logged              # not even a rejected one,
    assert "SECRET-EXCERPT" not in logged                    # and never request bodies.
