"""External policy service: decides whether a subject may act on a resource."""

from fastapi import FastAPI
from pydantic import BaseModel

app = FastAPI(title="policy-service")

GRANTS: set[tuple[str, str, str]] = {("alice", "read", "salary")}


class DecisionRequest(BaseModel):
    subject: str
    action: str
    resource: str


class DecisionResponse(BaseModel):
    allow: bool


@app.get("/healthz")
def healthz() -> dict[str, str]:
    return {"status": "ok"}


@app.post("/authorize")
def authorize(request: DecisionRequest) -> DecisionResponse:
    grant = (request.subject, request.action, request.resource)
    return DecisionResponse(allow=grant in GRANTS)
