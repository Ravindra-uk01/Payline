"""POST /events: ingest one feed event. Only feed credentials may call it.

Order of checks: authenticate (401/403) -> parse JSON (400) -> validate (422)
-> ingest transaction (200 / 409 / 5xx). The body is parsed by hand after
authentication, so an unauthenticated caller learns nothing about the schema.

Responses (all machine readable):
  200 {"status": "applied" | "stale" | "duplicate_revision", ...}
  200 {"status": "retry", "original_status": ..., ...}
  400 {"status": "rejected", "reason": "invalid_json"}
  422 {"status": "rejected", "reason": "invalid_event", "errors": [...]}
  409 {"status": "conflict", "reason": ...}
  503 {"status": "error", "reason": "database_unavailable", "retryable": true}
  500 {"status": "error", "reason": "internal_error", "retryable": true}
"""

import json
import logging

import psycopg
from fastapi import APIRouter, Depends, Request
from fastapi.concurrency import run_in_threadpool
from fastapi.responses import JSONResponse
from pydantic import ValidationError

from app.core.auth import Principal, require_feed
from app.schemas.events import EventIn
from app.services.event_service import EventConflict, ingest_event

router = APIRouter(tags=["events"])
log = logging.getLogger("payline.events")

TRANSIENT_DB_ERRORS = (psycopg.OperationalError, psycopg.InterfaceError, psycopg.errors.DeadlockDetected,
                       psycopg.errors.SerializationFailure)


def _reject_constant(name: str):
    raise ValueError(f"{name} is not valid JSON")


def _validation_errors(exc: ValidationError) -> list[dict]:
    # Field path and message only: never echo the submitted values back or into logs.
    return [
        {"field": ".".join(str(part) for part in err["loc"]) or "event", "message": err["msg"]}
        for err in exc.errors(include_input=False, include_url=False)
    ]


_EVENT_DOCS = {
    "requestBody": {
        "required": True,
        "content": {"application/json": {
            "schema": EventIn.model_json_schema(),
            "examples": {
                "upsert": {"summary": "Upsert a document revision", "value": {
                    "event_id": "demo-1", "document_id": "demo-doc", "revision": 1, "operation": "upsert",
                    "supplier": "Demo Supplies", "visibility": "operations",
                    "excerpt": "Demo schedule.\nPayment terms: net 14 days."}},
                "withdraw": {"summary": "Withdraw a document", "value": {
                    "event_id": "demo-2", "document_id": "demo-doc", "revision": 2, "operation": "withdraw"}},
                "replay_fixture_line_1": {"summary": "Fixture evt-001 (already ingested: returns retry)", "value": {
                    "event_id": "evt-001", "document_id": "terms-01", "revision": 1, "operation": "upsert",
                    "supplier": "Kite Bearings", "visibility": "operations",
                    "excerpt": "Alder purchase schedule.\nPayment terms: net 30 days."}},
            },
        }},
    },
}
_EVENT_RESPONSES = {
    200: {"description": "Recorded: status is applied, stale, duplicate_revision or retry"},
    400: {"description": "Body is not one JSON object"},
    401: {"description": "Missing or invalid token"},
    403: {"description": "Token is not a feed credential"},
    409: {"description": "event_id or (document_id, revision) reused with different content; nothing changed"},
    422: {"description": "Event failed validation; nothing changed"},
    503: {"description": "Database unavailable; nothing changed, safe to resend"},
}


@router.post("/events", summary="Ingest one feed event (feed tokens only)",
             openapi_extra=_EVENT_DOCS, responses=_EVENT_RESPONSES)
async def post_event(request: Request, principal: Principal = Depends(require_feed)) -> JSONResponse:
    try:
        data = json.loads(await request.body(), parse_constant=_reject_constant)
    except (ValueError, UnicodeDecodeError):
        return JSONResponse(status_code=400, content={"status": "rejected", "reason": "invalid_json"})
    if not isinstance(data, dict):
        return JSONResponse(status_code=400, content={"status": "rejected", "reason": "body_must_be_one_json_object"})

    try:
        event = EventIn.model_validate(data)
    except ValidationError as exc:
        return JSONResponse(status_code=422, content={
            "status": "rejected", "reason": "invalid_event", "errors": _validation_errors(exc),
        })

    try:
        result = await run_in_threadpool(ingest_event, principal, event)
    except EventConflict as exc:
        log.info("event conflict", extra={"fields": {
            "company": principal.company_id, "event_id": event.event_id,
            "document_id": event.document_id, "revision": event.revision, "reason": exc.reason}})
        return JSONResponse(status_code=409, content={
            "status": "conflict", "reason": exc.reason,
            "event_id": event.event_id, "document_id": event.document_id, "revision": event.revision,
        })
    except TRANSIENT_DB_ERRORS:
        log.error("ingest failed: database unavailable", exc_info=True,
                  extra={"fields": {"company": principal.company_id, "event_id": event.event_id}})
        return JSONResponse(status_code=503, headers={"Retry-After": "1"}, content={
            "status": "error", "reason": "database_unavailable", "retryable": True})
    except psycopg.Error:
        log.error("ingest failed: database error", exc_info=True,
                  extra={"fields": {"company": principal.company_id, "event_id": event.event_id}})
        # The transaction was rolled back, so sending the same event again is safe.
        return JSONResponse(status_code=500, content={
            "status": "error", "reason": "internal_error", "retryable": True})

    body = {"status": result.status, "event_id": result.event_id,
            "document_id": result.document_id, "revision": result.revision}
    if result.original_status:
        body["original_status"] = result.original_status
    return JSONResponse(status_code=200, content=body)
