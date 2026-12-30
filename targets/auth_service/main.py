"""External authentication service: opaque-token introspection (RFC 7662 style)."""

from fastapi import FastAPI
from pydantic import BaseModel

app = FastAPI(title="auth-service")

# Local demo fixtures, not real credentials.
TOKENS: dict[str, str] = {
    "demo-token-alice": "alice",
    "demo-token-bob": "bob",
    "demo-token-dana": "dana",
}


class TokenRequest(BaseModel):
    token: str


class IntrospectionResponse(BaseModel):
    active: bool
    sub: str | None = None


@app.get("/healthz")
def healthz() -> dict[str, str]:
    return {"status": "ok"}


@app.post("/introspect")
def introspect(request: TokenRequest) -> IntrospectionResponse:
    subject = TOKENS.get(request.token)
    return IntrospectionResponse(active=subject is not None, sub=subject)


@app.post("/revoke")
def revoke(request: TokenRequest) -> dict[str, bool]:
    TOKENS.pop(request.token, None)
    return {"revoked": True}
