-- 0001: initial schema for Payline.
-- Every business key includes company_id: two companies may use the same
-- document IDs, event IDs and supplier names, and must never see each other's data.

-- Credentials map an opaque bearer token to an identity, a company and a role.
-- Only the SHA-256 hash of each token is stored; the raw token is shown once at creation.
CREATE TABLE credentials (
    token_hash  text        PRIMARY KEY,
    identity    text        NOT NULL UNIQUE,
    company_id  text        NOT NULL,
    role        text        NOT NULL CHECK (role IN ('feed', 'operations', 'finance')),
    created_at  timestamptz NOT NULL DEFAULT now()
);

-- One row per accepted event_id (per company). Used for retry detection and audit.
-- payload_hash is a hash of the canonical JSON (sorted keys), so key order does not matter.
-- outcome is filled in before the ingest transaction commits.
CREATE TABLE events (
    company_id   text        NOT NULL,
    event_id     text        NOT NULL CHECK (event_id <> ''),
    payload_hash text        NOT NULL,
    payload      jsonb       NOT NULL,
    document_id  text        NOT NULL CHECK (document_id <> ''),
    revision     bigint      NOT NULL CHECK (revision > 0),
    operation    text        NOT NULL CHECK (operation IN ('upsert', 'withdraw')),
    outcome      text        CHECK (outcome IN ('applied', 'stale', 'duplicate_revision')),
    received_at  timestamptz NOT NULL DEFAULT now(),
    PRIMARY KEY (company_id, event_id)
);

-- One row per (document, revision) ever seen, stale ones included.
-- Lets us tell a duplicate revision (same business fields) from a conflicting
-- one (different business fields -> 409), even when that revision is already stale.
CREATE TABLE revisions (
    company_id     text        NOT NULL,
    document_id    text        NOT NULL,
    revision       bigint      NOT NULL CHECK (revision > 0),
    business_hash  text        NOT NULL,
    operation      text        NOT NULL CHECK (operation IN ('upsert', 'withdraw')),
    supplier       text,
    visibility     text        CHECK (visibility IN ('operations', 'finance')),
    excerpt        text,
    first_event_id text        NOT NULL,
    recorded_at    timestamptz NOT NULL DEFAULT now(),
    PRIMARY KEY (company_id, document_id, revision),
    FOREIGN KEY (company_id, first_event_id) REFERENCES events (company_id, event_id),
    CHECK (
        (operation = 'upsert'   AND supplier IS NOT NULL AND visibility IS NOT NULL AND excerpt IS NOT NULL)
     OR (operation = 'withdraw' AND supplier IS NULL     AND visibility IS NULL     AND excerpt IS NULL)
    )
);

-- Current state only: exactly one row per document, at its highest revision.
-- A withdrawn document keeps a tombstone row (state = 'withdrawn') holding its
-- revision, so delayed older upserts cannot bring it back. Because older
-- revisions are not kept here, /answers cannot fall back to them.
CREATE TABLE documents (
    company_id  text        NOT NULL,
    document_id text        NOT NULL,
    revision    bigint      NOT NULL CHECK (revision > 0),
    state       text        NOT NULL CHECK (state IN ('active', 'withdrawn')),
    supplier    text,
    visibility  text        CHECK (visibility IN ('operations', 'finance')),
    excerpt     text,
    updated_at  timestamptz NOT NULL DEFAULT now(),
    PRIMARY KEY (company_id, document_id),
    CHECK (
        (state = 'active'    AND supplier IS NOT NULL AND visibility IS NOT NULL AND excerpt IS NOT NULL)
     OR (state = 'withdrawn' AND supplier IS NULL     AND visibility IS NULL     AND excerpt IS NULL)
    )
);
