"""OpenAI-compatible chat/completions endpoint for key_gateway."""
import os
import httpx
import asyncio
import json
import logging
from typing import Dict, Any, List, Optional
from fastapi import APIRouter, HTTPException, Header, Request
from pydantic import BaseModel, Field

from key_gateway.broker import verify_and_consume, revoke_scoped_key
from key_gateway.config import LLM_BASE_URL, LLM_API_KEY, LLM_MODEL, configure_logging

logger = configure_logging()

router = APIRouter(prefix="/gateway/v1", tags=["gateway"])


class ChatMessage(BaseModel):
    role: str
    content: Optional[str] = None
    tool_calls: Optional[List[Dict[str, Any]]] = None
    tool_call_id: Optional[str] = None


class ChatCompletionRequest(BaseModel):
    model: str = Field(default=LLM_MODEL)
    messages: List[ChatMessage]
    tools: Optional[List[Dict[str, Any]]] = None
    tool_choice: Optional[str] = None
    max_tokens: Optional[int] = None
    temperature: Optional[float] = None


class ChatCompletionResponse(BaseModel):
    id: str
    object: str = "chat.completion"
    created: int
    model: str
    choices: List[Dict[str, Any]]
    usage: Dict[str, Any]


# Transient HTTP status codes that warrant retry
TRANSIENT_STATUS = {429, 500, 502, 503, 504}
MAX_RETRIES = 3
RETRY_BACKOFF_BASE = 1.0  # seconds


async def forward_to_nim(request_data: Dict[str, Any]) -> Dict[str, Any]:
    """Forward request to NVIDIA NIM API with retry on transient failures."""
    headers = {
        "Authorization": f"Bearer {LLM_API_KEY}",
        "Content-Type": "application/json",
    }

    async with httpx.AsyncClient(timeout=90.0) as client:
        for attempt in range(MAX_RETRIES + 1):
            try:
                resp = await client.post(
                    f"{LLM_BASE_URL}/chat/completions",
                    headers=headers,
                    json=request_data
                )

                if resp.status_code in TRANSIENT_STATUS and attempt < MAX_RETRIES:
                    wait = RETRY_BACKOFF_BASE * (2 ** attempt)
                    logger.warning(f"Transient error {resp.status_code}, retrying in {wait}s (attempt {attempt + 1}/{MAX_RETRIES})")
                    await asyncio.sleep(wait)
                    continue

                # Non-transient or max retries reached
                if resp.status_code >= 400:
                    logger.error(f"NIM API error {resp.status_code}: {resp.text}")
                    raise HTTPException(
                        status_code=resp.status_code,
                        detail=f"NIM API error: {resp.text}"
                    )

                return resp.json()

            except httpx.TimeoutException:
                if attempt < MAX_RETRIES:
                    wait = RETRY_BACKOFF_BASE * (2 ** attempt)
                    logger.warning(f"Timeout, retrying in {wait}s (attempt {attempt + 1}/{MAX_RETRIES})")
                    await asyncio.sleep(wait)
                    continue
                logger.error("NIM API timeout after retries")
                raise HTTPException(status_code=504, detail="NIM API timeout")

            except httpx.RequestError as e:
                if attempt < MAX_RETRIES:
                    wait = RETRY_BACKOFF_BASE * (2 ** attempt)
                    logger.warning(f"Network error: {e}, retrying in {wait}s (attempt {attempt + 1}/{MAX_RETRIES})")
                    await asyncio.sleep(wait)
                    continue
                logger.error(f"Network error after retries: {e}")
                raise HTTPException(status_code=502, detail=f"Network error: {e}")

    raise HTTPException(status_code=502, detail="Max retries exceeded")


@router.post("/chat/completions", response_model=ChatCompletionResponse)
async def chat_completions(
    request: ChatCompletionRequest,
    authorization: str = Header(None, alias="Authorization"),
    x_task_id: str = Header(None, alias="X-Task-Id")
):
    """OpenAI-compatible chat completions endpoint with scoped key auth."""
    # Validate Authorization header
    if not authorization or not authorization.startswith("Bearer "):
        raise HTTPException(status_code=401, detail="Missing or invalid Authorization header")

    scoped_key = authorization[7:]  # Remove "Bearer "

    # Validate X-Task-Id
    if not x_task_id:
        raise HTTPException(status_code=400, detail="Missing X-Task-Id header")

    # Verify and consume scoped key
    auth_result = verify_and_consume(scoped_key, x_task_id)
    if not auth_result["ok"]:
        status_map = {
            "invalid_key": 401,
            "revoked": 401,
            "wrong_task": 403,
            "expired": 401,
            "budget_exceeded": 403,
        }
        raise HTTPException(
            status_code=status_map.get(auth_result["error"], 401),
            detail=auth_result["message"]
        )

    logger.info(f"Authorized call for task {x_task_id}, calls_remaining={auth_result['calls_remaining']}")

    # Prepare request for NIM
    request_data = request.model_dump(exclude_none=True)
    logger.info(f"Forwarding to NIM: model={request_data.get('model')}, tools={len(request_data.get('tools', []))}")

    # Forward to NVIDIA NIM
    try:
        nim_response = await forward_to_nim(request_data)
        logger.info(f"NIM response OK: choices={len(nim_response.get('choices', []))}")
    except HTTPException as e:
        logger.error(f"NIM HTTP error {e.status_code}: {e.detail}")
        raise
    except Exception as e:
        logger.error(f"NIM unexpected error: {type(e).__name__}: {repr(e)}")
        raise HTTPException(status_code=502, detail=f"NIM error: {type(e).__name__}: {repr(e)}")

    return nim_response


@router.post("/chat/completions/revoke")
async def revoke_key(
    request: Request,
    authorization: str = Header(None, alias="Authorization")
):
    """Revoke the scoped key used in this request."""
    if not authorization or not authorization.startswith("Bearer "):
        raise HTTPException(status_code=401, detail="Missing or invalid Authorization header")

    scoped_key = authorization[7:]
    result = revoke_scoped_key(scoped_key)
    return result