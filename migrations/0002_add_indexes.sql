-- 0002: indexes for the read path and for auditing.
-- Plain CREATE INDEX (not CONCURRENTLY) because the runner applies each
-- migration inside a transaction. For a large live table this would become a
-- separate, non-transactional migration using CREATE INDEX CONCURRENTLY.

-- /answers looks up active documents by company and case-insensitive, trimmed supplier name.
CREATE INDEX documents_supplier_lookup
    ON documents (company_id, lower(btrim(supplier)))
    WHERE state = 'active';

-- Audit: "which events touched this document?"
CREATE INDEX events_document_lookup
    ON events (company_id, document_id, revision);
