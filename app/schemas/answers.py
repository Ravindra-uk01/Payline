"""The /answers request and response.

Questions are intentionally structured: one supported question, matched with
case and surrounding whitespace ignored. The response has the SAME shape for
every outcome, so "no such supplier" and "evidence you may not see" are
indistinguishable to the caller.
"""

from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, StringConstraints, field_validator

SUPPORTED_QUESTION = "What are the payment terms?"


class AnswerRequest(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)

    supplier: Annotated[str, StringConstraints(min_length=1, max_length=500)]
    question: Annotated[str, StringConstraints(min_length=1, max_length=500)]

    @field_validator("supplier")
    @classmethod
    def supplier_not_blank(cls, value: str) -> str:
        if not value.strip():
            raise ValueError("must not be blank")
        if "\x00" in value:
            raise ValueError("must not contain NUL characters")
        return value

    def is_supported_question(self) -> bool:
        return self.question.strip().lower() == SUPPORTED_QUESTION.lower()


class Citation(BaseModel):
    document_id: str
    revision: int
    line: str  # the exact supporting line from the excerpt


class AnswerResponse(BaseModel):
    status: Literal["answered", "insufficient_evidence", "conflicting_evidence"]
    supplier: str  # as asked (trimmed), echoed for the caller's convenience
    net_days: int | None  # only set when status == "answered"
    citations: list[Citation]
