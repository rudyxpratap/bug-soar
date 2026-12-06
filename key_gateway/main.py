"""key_gateway FastAPI server: broker (issue/revoke) + gateway (chat/completions)."""
import os
import sys
from fastapi import FastAPI, HTTPException, Header
from pydantic import BaseModel
from typing import Optional

from key_gateway.config import (
    validate_env, configure_logging,
    GATEWAY_HOST, GATEWAY_PORT,
    BROKER_ADMIN_TOKEN
)
from key_gateway.broker import init_db, issue_scoped_key, revoke_scoped_key
from key_gateway.gateway import router as gateway_router

# Validate environment on import
validate_env()

# Configure logging
logger = configure_logging()

app = FastAPI(title="key_gateway", version="1.0.0")

# Include gateway router
app.include_router(gateway_router)


class IssueKeyRequest(BaseModel):
    task_id: str
    ttl_seconds: Optional[int] = None
    max_calls: Optional[int] = None


class IssueKeyResponse(BaseModel):
    key_id: str
    scoped_key: str
    task_id: str
    ttl_seconds: int
    max_calls: int
    issued_at: int
    expires_at: int


class RevokeKeyRequest(BaseModel):
    scoped_key: str


@app.on_event("startup")
async def startup_event():
    """Initialize broker database on startup."""
    init_db()
    logger.info(f"key_gateway starting on {GATEWAY_HOST}:{GATEWAY_PORT}")


@app.get("/health")
async def health():
    return {"status": "ok", "service": "key_gateway"}


@app.post("/broker/issue", response_model=IssueKeyResponse)
async def issue_key(
    request: IssueKeyRequest,
    authorization: str = Header(None, alias="Authorization")
):
    """Issue a new scoped key. Requires BROKER_ADMIN_TOKEN."""
    if not authorization or not authorization.startswith("Bearer "):
        raise HTTPException(status_code=401, detail="Missing or invalid Authorization header")

    token = authorization[7:]
    if token != BROKER_ADMIN_TOKEN:
        raise HTTPException(status_code=403, detail="Invalid admin token")

    # Use defaults from env if not provided
    ttl = request.ttl_seconds or int(os.environ.get("SCOPED_KEY_TTL_SECONDS", "300"))
    max_calls = request.max_calls or int(os.environ.get("SCOPED_KEY_MAX_CALLS", "10"))

    issued = issue_scoped_key(request.task_id, ttl, max_calls)
    logger.info(f"Issued scoped key {issued['key_id']} for task {request.task_id}")

    return IssueKeyResponse(**issued)


@app.post("/broker/revoke")
async def revoke_key(
    request: RevokeKeyRequest,
    authorization: str = Header(None, alias="Authorization")
):
    """Revoke a scoped key. Requires BROKER_ADMIN_TOKEN."""
    if not authorization or not authorization.startswith("Bearer "):
        raise HTTPException(status_code=401, detail="Missing or invalid Authorization header")

    token = authorization[7:]
    if token != BROKER_ADMIN_TOKEN:
        raise HTTPException(status_code=403, detail="Invalid admin token")

    result = revoke_scoped_key(request.scoped_key)
    logger.info(f"Revoked scoped key: {result['revoked']}")

    return result


if __name__ == "__main__":
    import uvicorn
    uvicorn.run("key_gateway.main:app", host=GATEWAY_HOST, port=GATEWAY_PORT, reload=False)