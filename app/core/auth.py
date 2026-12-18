"""Bearer-token authentication and role checks.

The credential alone decides WHO the caller is, WHICH company they act for and
WHAT they may do. Request bodies never carry a company, so a caller cannot
reach another company's data by editing JSON.

Roles:
  feed        -> may call POST /events only
  operations  -> may call POST /answers; sees operations documents
  finance     -> may call POST /answers; sees operations and finance documents
"""

from dataclasses import dataclass

from fastapi import Depends, HTTPException, Request, status
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer

from app.core.security import hash_token
from app.db import queries
from app.db.connection import get_pool

READER_ROLES = frozenset({"operations", "finance"})

# Declares "Bearer token" in the OpenAPI spec, so Swagger UI (/docs) shows an
# Authorize button and sends the header. auto_error=False: we still parse the
# header ourselves below, so missing/invalid tokens keep our exact 401 response.
bearer_scheme = HTTPBearer(auto_error=False, description="A Payline token, e.g. from credentials.demo.env")


@dataclass(frozen=True)
class Principal:
    identity: str
    company_id: str
    role: str

    @property
    def visible_visibilities(self) -> tuple[str, ...]:
        return ("operations", "finance") if self.role == "finance" else ("operations",)


def _unauthorized() -> HTTPException:
    # Same response for missing, malformed and unknown tokens: no hint about which.
    return HTTPException(
        status_code=status.HTTP_401_UNAUTHORIZED,
        detail="missing_or_invalid_token",
        headers={"WWW-Authenticate": "Bearer"},
    )


def get_principal(
    request: Request,
    _docs_only: HTTPAuthorizationCredentials | None = Depends(bearer_scheme),
) -> Principal:
    header = request.headers.get("authorization", "")
    scheme, _, token = header.partition(" ")
    token = token.strip()
    if scheme.lower() != "bearer" or not token:
        raise _unauthorized()

    with get_pool().connection() as conn:
        row = conn.execute(queries.FIND_CREDENTIAL, (hash_token(token),)).fetchone()
    if row is None:
        raise _unauthorized()

    principal = Principal(identity=row[0], company_id=row[1], role=row[2])
    request.state.principal = principal  # lets the request logger record who called
    return principal


def require_feed(principal: Principal = Depends(get_principal)) -> Principal:
    if principal.role != "feed":
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="feed_credential_required")
    return principal


def require_reader(principal: Principal = Depends(get_principal)) -> Principal:
    if principal.role not in READER_ROLES:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="reader_credential_required")
    return principal
