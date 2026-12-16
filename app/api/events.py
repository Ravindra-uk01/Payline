"""POST /events: ingest one feed event. Only feed credentials may call it.

Phase 1 wires up authentication and authorisation; the ingest logic lands in Phase 2.
"""

from fastapi import APIRouter, Depends
from fastapi.responses import JSONResponse

from app.core.auth import Principal, require_feed

router = APIRouter(tags=["events"])


@router.post("/events")
def ingest_event(principal: Principal = Depends(require_feed)) -> JSONResponse:
    return JSONResponse(status_code=501, content={"detail": "not_implemented"})
