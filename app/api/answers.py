"""POST /answers: answer a payment-terms question with evidence. Readers only.

Phase 1 wires up authentication and authorisation; the answer logic lands in Phase 3.
"""

from fastapi import APIRouter, Depends
from fastapi.responses import JSONResponse

from app.core.auth import Principal, require_reader

router = APIRouter(tags=["answers"])


@router.post("/answers")
def answer_question(principal: Principal = Depends(require_reader)) -> JSONResponse:
    return JSONResponse(status_code=501, content={"detail": "not_implemented"})
