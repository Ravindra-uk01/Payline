"""Answer "What are the payment terms?" for one supplier, with evidence.

Rules (from the exercise):
  * Only each document's latest revision counts; withdrawn documents and latest
    revisions the caller may not see contribute nothing (no fallback).
  * Operations readers see operations documents; finance sees both.
  * A line supplies a term only if it is exactly "Payment terms: net N days."
    with N a positive integer. Everything else in an excerpt is just content.
  * All supporting lines agree    -> answered, net_days, citations
    No supporting line            -> insufficient_evidence
    Supporting lines disagree     -> conflicting_evidence, citations, no value
  * Documents are independent: a newer revision replaces only its own document.
"""

import logging
import re

from app.core.auth import Principal
from app.db import queries
from app.db.connection import get_pool
from app.schemas.answers import AnswerResponse, Citation

log = logging.getLogger("payline.answers")

# Exact form, whole line, case-sensitive. N: positive integer without leading zeros.
TERMS_LINE = re.compile(r"Payment terms: net ([1-9][0-9]*) days\.")


def supporting_lines(excerpt: str) -> list[tuple[str, int]]:
    """Return (exact line, N) for every line that states payment terms."""
    found = []
    for raw in excerpt.split("\n"):
        line = raw[:-1] if raw.endswith("\r") else raw  # tolerate CRLF line endings
        match = TERMS_LINE.fullmatch(line)
        if match:
            found.append((line, int(match.group(1))))
    return found


def answer_payment_terms(principal: Principal, supplier: str) -> AnswerResponse:
    supplier = supplier.strip()
    with get_pool().connection() as conn:
        rows = conn.execute(
            queries.FIND_EVIDENCE_DOCUMENTS,
            (principal.company_id, list(principal.visible_visibilities), supplier),
        ).fetchall()

    citations: list[Citation] = []
    values: set[int] = set()
    for document_id, revision, excerpt in rows:
        for line, days in supporting_lines(excerpt):
            citations.append(Citation(document_id=document_id, revision=revision, line=line))
            values.add(days)

    if not citations:
        status, net_days = "insufficient_evidence", None
    elif len(values) == 1:
        status, net_days = "answered", values.pop()
    else:
        status, net_days = "conflicting_evidence", None

    # Log the outcome only: no supplier names, excerpts or document contents.
    log.info("question answered", extra={"fields": {
        "company": principal.company_id, "identity": principal.identity,
        "status": status, "citations": len(citations)}})
    return AnswerResponse(status=status, supplier=supplier, net_days=net_days, citations=citations)
