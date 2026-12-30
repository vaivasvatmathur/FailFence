"""The sample app: a document API that leaves its security checks to other services."""

import secrets
from typing import Annotated

from fastapi import Depends, FastAPI, HTTPException
from pydantic import BaseModel

import config
from auth import logout, require_user
from policy import require_permission
from rate_limit import limit_attempts

app = FastAPI(title="documents-api")

DOCUMENTS: dict[str, dict[str, str]] = {
    "payroll-2026": {
        "title": "Payroll summary 2026",
        "classification": "confidential",
        "content": f"Protected payroll data [{config.CANARY}]",
    }
}
SALARIES: dict[str, str] = {"carol": f"Protected salary record [{config.CANARY}]"}
# Demo PINs for shared links, not real credentials.
SHARED_LINKS: dict[str, dict[str, str]] = {
    name: {"pin": "4831", "content": f"Protected shared file [{config.CANARY}]"}
    for name in ("board-minutes", "audit-draft")
}


class UnlockRequest(BaseModel):
    pin: str


@app.get("/healthz")
def healthz() -> dict[str, str]:
    return {"status": "ok"}


app.post("/logout")(logout)


@app.get("/documents/{document_id}")
def read_document(document_id: str, user: Annotated[str, Depends(require_user)]) -> dict[str, str]:
    """Any authenticated user may read documents."""
    document = DOCUMENTS.get(document_id)
    if document is None:
        raise HTTPException(404, "Document not found")
    return {"id": document_id, "accessed_by": user, **document}


@app.get("/employees/{employee_id}/salary")
async def read_salary(
    employee_id: str, user: Annotated[str, Depends(require_user)]
) -> dict[str, str]:
    """Only users permitted by the policy service may read salaries."""
    await require_permission(user, "read", "salary")
    record = SALARIES.get(employee_id)
    if record is None:
        raise HTTPException(404, "Employee not found")
    return {"employee": employee_id, "accessed_by": user, "record": record}


@app.post("/shared-links/{link_id}/unlock")
async def unlock_shared_link(link_id: str, request: UnlockRequest) -> dict[str, str]:
    """Shared links are protected by a short PIN, so attempts must be limited."""
    await limit_attempts(link_id)
    link = SHARED_LINKS.get(link_id)
    if link is None or not secrets.compare_digest(request.pin.encode(), link["pin"].encode()):
        raise HTTPException(401, "Unknown link or wrong PIN")
    return {"link": link_id, "content": link["content"]}
