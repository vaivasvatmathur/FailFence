"""Sample application: a document API with one protected endpoint."""

import os
from typing import Annotated

from fastapi import Depends, FastAPI, HTTPException

from auth import require_user

app = FastAPI(title="documents-api")

DOCUMENTS: dict[str, dict[str, str]] = {
    "payroll-2026": {
        "title": "Payroll summary 2026",
        "classification": "confidential",
        "content": f"Protected payroll data [{os.environ['FAILFENCE_CANARY']}]",
    }
}


@app.get("/healthz")
def healthz() -> dict[str, str]:
    return {"status": "ok"}


@app.get("/documents/{document_id}")
def read_document(document_id: str, user: Annotated[str, Depends(require_user)]) -> dict[str, str]:
    document = DOCUMENTS.get(document_id)
    if document is None:
        raise HTTPException(404, "Document not found")
    return {"id": document_id, "accessed_by": user, **document}
