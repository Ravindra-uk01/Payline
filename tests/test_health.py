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


def test_readyz_reports_an_unmigrated_database(client, db):
    # The database is reachable but schema_migrations doesn't exist (e.g. a fresh Neon branch).
    db.execute("ALTER TABLE schema_migrations RENAME TO schema_migrations_hidden")
    try:
        response = client.get("/readyz")
        assert response.status_code == 503
        assert response.json() == {"status": "not_ready", "reason": "schema_not_migrated", "expected_version": "0002"}
    finally:
        db.execute("ALTER TABLE schema_migrations_hidden RENAME TO schema_migrations")
