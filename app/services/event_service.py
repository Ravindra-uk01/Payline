"""Ingest one feed event atomically.

Everything happens in ONE database transaction, so the event record and the
document update are committed together or not at all:

  1. Claim the event_id            -> already there? same payload = "retry", else 409
  2. Claim the (document, revision) -> already there? same business fields =
                                       "duplicate_revision", else 409 (even if stale)
  3. Apply to the document          -> higher revision = "applied", else "stale"
  4. Store the outcome on the event, commit.

A 409 raises inside the transaction, so nothing from that request is kept.
After any database error the transaction rolls back, so the caller can simply
send the same event again.

Concurrency: steps 1-3 use INSERT ... ON CONFLICT, which makes a second
transaction touching the same key WAIT for the first to finish, then see its
result. No session state is used, so this works through Neon's pooler.
"""

import hashlib
import json
import logging
from dataclasses import dataclass

import psycopg
from psycopg.types.json import Jsonb

from app.core.auth import Principal
from app.db import queries
from app.db.connection import get_pool
from app.schemas.events import EventIn

log = logging.getLogger("payline.ingest")

MAX_ATTEMPTS = 3  # for deadlocks / serialization failures, which are safe to retry


@dataclass(frozen=True)
class IngestResult:
    status: str  # applied | stale | retry | duplicate_revision
    event_id: str
    document_id: str
    revision: int
    original_status: str | None = None  # for "retry": what the first delivery did


class EventConflict(Exception):
    """Maps to HTTP 409. Raised inside the transaction so it rolls back."""

    def __init__(self, reason: str):
        super().__init__(reason)
        self.reason = reason


def canonical_hash(data: dict) -> str:
    """Hash of JSON with sorted keys, so key order never matters."""
    text = json.dumps(data, sort_keys=True, separators=(",", ":"), ensure_ascii=False)
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def ingest_event(principal: Principal, event: EventIn) -> IngestResult:
    for attempt in range(1, MAX_ATTEMPTS + 1):
        try:
            result = _ingest_once(principal.company_id, event)
        except (psycopg.errors.DeadlockDetected, psycopg.errors.SerializationFailure):
            if attempt == MAX_ATTEMPTS:
                raise
            log.warning("ingest retrying after transient conflict",
                        extra={"fields": {"company": principal.company_id, "event_id": event.event_id,
                                          "attempt": attempt}})
            continue
        log.info("event ingested", extra={"fields": {
            "company": principal.company_id, "event_id": event.event_id,
            "document_id": event.document_id, "revision": event.revision, "status": result.status,
        }})
        return result
    raise AssertionError("unreachable")


def _ingest_once(company_id: str, event: EventIn) -> IngestResult:
    payload = event.payload()
    payload_hash = canonical_hash(payload)
    business = event.business_fields()
    business_hash = canonical_hash(business)
    is_upsert = event.operation == "upsert"

    def result(status: str, original: str | None = None) -> IngestResult:
        return IngestResult(status, event.event_id, event.document_id, event.revision, original)

    # The pool's context manager commits on success and rolls back on any exception.
    with get_pool().connection() as conn, conn.transaction():
        # 1. Event identity: retry or reused-ID conflict?
        claimed = conn.execute(queries.INSERT_EVENT, (
            company_id, event.event_id, payload_hash, Jsonb(payload),
            event.document_id, event.revision, event.operation,
        )).fetchone()
        if claimed is None:
            stored_hash, stored_outcome = conn.execute(
                queries.FIND_EVENT, (company_id, event.event_id)
            ).fetchone()
            if stored_hash == payload_hash:
                return result("retry", original=stored_outcome)  # nothing written
            raise EventConflict("event_id_reused_with_different_payload")

        # 2. Revision identity: duplicate or conflicting content for this revision?
        claimed = conn.execute(queries.INSERT_REVISION, (
            company_id, event.document_id, event.revision, business_hash, event.operation,
            event.supplier, event.visibility, event.excerpt, event.event_id,
        )).fetchone()
        if claimed is None:
            (stored_business_hash,) = conn.execute(
                queries.FIND_REVISION, (company_id, event.document_id, event.revision)
            ).fetchone()
            if stored_business_hash != business_hash:
                raise EventConflict("revision_reused_with_different_content")
            outcome = "duplicate_revision"
        else:
            # 3. Move the document forward only if this revision is the highest.
            applied = conn.execute(queries.APPLY_TO_DOCUMENT, (
                company_id, event.document_id, event.revision,
                "active" if is_upsert else "withdrawn",
                event.supplier, event.visibility, event.excerpt,
            )).fetchone()
            outcome = "applied" if applied else "stale"

        # 4. Record the outcome with the event; commit happens on leaving the block.
        conn.execute(queries.SET_EVENT_OUTCOME, (outcome, company_id, event.event_id))
        return result(outcome)
