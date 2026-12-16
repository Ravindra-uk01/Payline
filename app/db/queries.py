"""SQL used by the application. Kept in one place so every query is easy to review
for company scoping: any query touching business data must filter on company_id."""

FIND_CREDENTIAL = """
    SELECT identity, company_id, role
    FROM credentials
    WHERE token_hash = %s
"""

# --- Ingest (POST /events). All run inside ONE transaction, in this order. ---

# Step 1: claim the event_id. If another transaction holds the same (company, event_id)
# uncommitted, Postgres makes this statement wait until that one commits or rolls back.
INSERT_EVENT = """
    INSERT INTO events (company_id, event_id, payload_hash, payload, document_id, revision, operation)
    VALUES (%s, %s, %s, %s, %s, %s, %s)
    ON CONFLICT (company_id, event_id) DO NOTHING
    RETURNING event_id
"""

FIND_EVENT = """
    SELECT payload_hash, outcome
    FROM events
    WHERE company_id = %s AND event_id = %s
"""

# Step 2: claim the (document, revision) slot. Same waiting behaviour as step 1.
INSERT_REVISION = """
    INSERT INTO revisions (company_id, document_id, revision, business_hash,
                           operation, supplier, visibility, excerpt, first_event_id)
    VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s)
    ON CONFLICT (company_id, document_id, revision) DO NOTHING
    RETURNING revision
"""

FIND_REVISION = """
    SELECT business_hash
    FROM revisions
    WHERE company_id = %s AND document_id = %s AND revision = %s
"""

# Step 3: move the document forward only if this revision is higher.
# ON CONFLICT ... DO UPDATE locks the document row and re-checks the WHERE clause
# against the latest committed version, so concurrent writers can never move a
# document backwards. A returned row means "applied"; no row means "stale".
# Withdrawals store state='withdrawn' and NULL business fields: a tombstone that
# keeps the revision, so older upserts stay stale.
APPLY_TO_DOCUMENT = """
    INSERT INTO documents AS d (company_id, document_id, revision, state, supplier, visibility, excerpt)
    VALUES (%s, %s, %s, %s, %s, %s, %s)
    ON CONFLICT (company_id, document_id) DO UPDATE
        SET revision   = EXCLUDED.revision,
            state      = EXCLUDED.state,
            supplier   = EXCLUDED.supplier,
            visibility = EXCLUDED.visibility,
            excerpt    = EXCLUDED.excerpt,
            updated_at = now()
        WHERE d.revision < EXCLUDED.revision
    RETURNING revision
"""

# Step 4: record what happened, for retries and audit.
SET_EVENT_OUTCOME = """
    UPDATE events SET outcome = %s
    WHERE company_id = %s AND event_id = %s
"""

# --- Answers (POST /answers) ---

# Current state only: `documents` holds each document's LATEST revision, so a
# withdrawn or hidden latest revision simply matches nothing here; older
# revisions are never consulted, so there is no way to fall back to them.
# Scoped by the caller's company and the visibilities their role may see.
FIND_EVIDENCE_DOCUMENTS = """
    SELECT document_id, revision, excerpt
    FROM documents
    WHERE company_id = %s
      AND state = 'active'
      AND visibility = ANY(%s)
      AND lower(btrim(supplier)) = lower(%s)
    ORDER BY document_id
"""
