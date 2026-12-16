"""POST /answers: answer a payment-terms question with evidence. Readers only.

Order of checks: authenticate (401/403) -> parse JSON (400) -> validate (422)
-> supported question? (400) -> answer (200).

Every answer uses HTTP 200 and the same shape:
  {"status": "answered" | "insufficient_evidence" | "conflicting_evidence",
   "supplier": ..., "net_days": int | null, "citations": [{document_id, revision, line}]}
An unknown supplier and a supplier whose only evidence is hidden from the caller
get exactly the same response.
"""

import json

from fastapi import APIRouter, Depends, Request
from fastapi.concurrency import run_in_threadpool
from fastapi.responses import JSONResponse
from pydantic import ValidationError

from app.core.auth import Principal, require_reader
from app.schemas.answers import SUPPORTED_QUESTION, AnswerRequest
from app.services.answer_service import answer_payment_terms

router = APIRouter(tags=["answers"])


def _reject_constant(name: str):
    raise ValueError(f"{name} is not valid JSON")


@router.post("/answers")
async def post_answer(request: Request, principal: Principal = Depends(require_reader)) -> JSONResponse:
    try:
        data = json.loads(await request.body(), parse_constant=_reject_constant)
    except (ValueError, UnicodeDecodeError):
        return JSONResponse(status_code=400, content={"status": "rejected", "reason": "invalid_json"})
    if not isinstance(data, dict):
        return JSONResponse(status_code=400, content={"status": "rejected", "reason": "body_must_be_one_json_object"})

    try:
        question = AnswerRequest.model_validate(data)
    except ValidationError as exc:
        errors = [{"field": ".".join(str(p) for p in e["loc"]) or "request", "message": e["msg"]}
                  for e in exc.errors(include_input=False, include_url=False)]
        return JSONResponse(status_code=422, content={"status": "rejected", "reason": "invalid_request", "errors": errors})

    if not question.is_supported_question():
        return JSONResponse(status_code=400, content={
            "status": "rejected", "reason": "unsupported_question", "supported_questions": [SUPPORTED_QUESTION]})

    answer = await run_in_threadpool(answer_payment_terms, principal, question.supplier)
    return JSONResponse(status_code=200, content=answer.model_dump())
