"""GET /whoami: shows which identity, company and role a token maps to.

Useful when helping a customer debug "why can't I see X?": it confirms the
credential is valid and which company/role it acts as, without exposing the token.
"""

from fastapi import APIRouter, Depends

from app.core.auth import Principal, get_principal

router = APIRouter(tags=["auth"])


@router.get("/whoami")
def whoami(principal: Principal = Depends(get_principal)) -> dict:
    return {"identity": principal.identity, "company": principal.company_id, "role": principal.role}
