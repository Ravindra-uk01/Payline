def test_healthz_is_ok(client):
    response = client.get("/healthz")
    assert response.status_code == 200
    assert response.json() == {"status": "ok"}


def test_readyz_reports_latest_schema(client):
    response = client.get("/readyz")
    assert response.status_code == 200
    assert response.json() == {"status": "ready", "schema_version": "0002"}


def test_readyz_fails_when_schema_is_behind(client, db):
    # Simulate a deploy whose image expects a migration the DB does not have yet.
    row = db.execute("SELECT version, filename, checksum FROM schema_migrations WHERE version = '0002'").fetchone()
    db.execute("DELETE FROM schema_migrations WHERE version = '0002'")
    try:
        response = client.get("/readyz")
        assert response.status_code == 503
        assert response.json()["reason"] == "schema_mismatch"
    finally:
        db.execute("INSERT INTO schema_migrations (version, filename, checksum) VALUES (%s, %s, %s)", row)
