from tests.conftest import run_migrations


def test_rerunning_migrations_is_a_no_op(db):
    result = run_migrations()
    assert result.returncode == 0, result.stderr
    assert "APPLIED" not in result.stdout
    versions = [r[0] for r in db.execute("SELECT version FROM schema_migrations ORDER BY version")]
    assert versions == ["0001", "0002"]


def test_edited_migration_is_refused(db):
    # An applied migration must never change; the runner detects it by checksum.
    original = db.execute("SELECT checksum FROM schema_migrations WHERE version = '0001'").fetchone()[0]
    db.execute("UPDATE schema_migrations SET checksum = 'tampered' WHERE version = '0001'")
    try:
        result = run_migrations()
        assert result.returncode != 0
        assert "changed after it was applied" in result.stderr
    finally:
        db.execute("UPDATE schema_migrations SET checksum = %s WHERE version = '0001'", (original,))


def test_schema_enforces_company_scoped_keys(db, clean):
    # Same document_id in two companies must be allowed (Alder and Birch both have terms-01).
    db.execute("BEGIN")
    try:
        for company in ("alder", "birch"):
            db.execute(
                "INSERT INTO documents (company_id, document_id, revision, state, supplier, visibility, excerpt) "
                "VALUES (%s, 'terms-01', 1, 'active', 'Kite Bearings', 'operations', 'x')",
                (company,),
            )
        count = db.execute("SELECT count(*) FROM documents WHERE document_id = 'terms-01'").fetchone()[0]
        assert count == 2
    finally:
        db.execute("ROLLBACK")
