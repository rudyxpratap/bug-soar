import os
import json
import traceback
import uuid
from datetime import datetime
from typing import Any

import httpx
from fastapi import FastAPI, Request, Response
from fastapi.responses import JSONResponse
from fastapi.middleware.cors import CORSMiddleware

from orders import receipt, discount
from payments import charge

N8N_WEBHOOK_URL = os.getenv("N8N_WEBHOOK_URL", "http://localhost:5678/webhook/bug-soar-error")

app = FastAPI(title="Victim Orders Service", version="1.0.0")

app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

request_count = 0
error_count = 0
latencies = []


async def post_incident_to_n8n(payload: dict[str, Any]) -> None:
    """Post 5xx incident to n8n webhook."""
    try:
        async with httpx.AsyncClient(timeout=5.0) as client:
            await client.post(N8N_WEBHOOK_URL, json=payload)
    except Exception:
        pass  # Fire and forget - don't block the response


@app.middleware("http")
async def metrics_and_exception_middleware(request: Request, call_next):
    global request_count, error_count, latencies
    request_count += 1
    start = datetime.utcnow()

    try:
        response = await call_next(request)
    except Exception as exc:
        error_count += 1
        latency = (datetime.utcnow() - start).total_seconds() * 1000
        latencies.append(latency)

        # Build incident payload
        body = await request.body()
        try:
            payload_json = json.loads(body) if body else {}
        except Exception:
            payload_json = {"raw": body.decode("utf-8", errors="replace")}

        incident = {
            "incident_id": str(uuid.uuid4()),
            "timestamp": datetime.utcnow().isoformat(),
            "service": "victim_app",
            "endpoint": request.url.path,
            "method": request.method,
            "exception_type": type(exc).__name__,
            "message": str(exc),
            "stack_trace": "".join(traceback.format_exception(type(exc), exc, exc.__traceback__)),
            "headers": dict(request.headers),
            "payload": payload_json,
        }

        await post_incident_to_n8n(incident)
        return JSONResponse(
            status_code=500,
            content={"error": "Internal Server Error", "incident_id": incident["incident_id"]}
        )

    latency = (datetime.utcnow() - start).total_seconds() * 1000
    latencies.append(latency)
    if len(latencies) > 1000:
        latencies = latencies[-1000:]

    if response.status_code >= 500:
        error_count += 1

    return response


app.include_router(receipt.router)
app.include_router(discount.router)
app.include_router(charge.router)


@app.get("/health")
async def health():
    return {"status": "ok", "service": "victim_app"}


@app.get("/metrics")
async def metrics():
    total = request_count
    errors = error_count
    error_rate = (errors / total * 100) if total > 0 else 0
    avg_latency = sum(latencies) / len(latencies) if latencies else 0
    p95_latency = sorted(latencies)[int(len(latencies) * 0.95)] if latencies else 0

    return {
        "total_requests": total,
        "error_count": errors,
        "error_rate_percent": round(error_rate, 2),
        "avg_latency_ms": round(avg_latency, 2),
        "p95_latency_ms": round(p95_latency, 2),
        "recent_latencies": latencies[-10:] if latencies else []
    }


if __name__ == "__main__":
    import uvicorn
    uvicorn.run(app, host="0.0.0.0", port=8001)