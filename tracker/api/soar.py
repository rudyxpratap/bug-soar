from fastapi import APIRouter, HTTPException, Request
from typing import Dict, Any, Optional
import hashlib
import json
import subprocess
import httpx
import os
from pathlib import Path

from tracker.db import (
    create_incident, check_cooldown, increment_hit_count, log_event,
    get_incident, update_incident, list_incidents, search_past_incidents,
    clear_expired_cooldowns
)
from tracker.supervisor import get_supervisor
from tracker.models import (
    IncidentCreate, IncidentResponse, CooldownResponse,
    HitResponse, RevertResponse, EventLog, AgentTriggerRequest, AgentTriggerResponse
)

router = APIRouter(prefix="/api/soar", tags=["soar"])


def compute_fingerprint(service: str, endpoint: str, exception_type: str, stack_trace: str) -> str:
    """Compute stable error fingerprint from key attributes."""
    # Extract the crashing file:line from stack trace
    file_line = "unknown"
    for line in stack_trace.split("\n"):
        if "File \"" in line and "line" in line:
            # Format: File "path/to/file.py", line 123, in function
            parts = line.strip().split(",")
            if len(parts) >= 2:
                file_part = parts[0].replace('File "', '').replace('"', '')
                line_part = parts[1].strip().replace('line ', '')
                file_line = f"{file_part}:{line_part}"
            break

    raw = f"{service}|{endpoint}|{exception_type}|{file_line}"
    return hashlib.sha256(raw.encode()).hexdigest()[:32]


@router.get("/cooldown/{fingerprint}", response_model=CooldownResponse)
async def get_cooldown(fingerprint: str):
    """Check if a fingerprint is in cooldown or has an active incident."""
    clear_expired_cooldowns()
    result = check_cooldown(fingerprint)
    return CooldownResponse(**result)


@router.post("/incidents", response_model=IncidentResponse)
async def create_incident_endpoint(request: IncidentCreate):
    """Create a new incident and start cooldown (called by n8n after dedupe check)."""
    result = create_incident(
        fingerprint=request.fingerprint,
        service=request.service,
        endpoint=request.endpoint,
        method=request.method,
        payload_json=request.payload_json,
        stack_trace=request.stack_trace,
        metrics_snapshot=request.metrics_snapshot_json,
        cooldown_seconds=request.cooldown_seconds
    )
    return IncidentResponse(**result)


@router.post("/incidents/{incident_id}/hit", response_model=HitResponse)
async def hit_incident(incident_id: str):
    """Increment hit count for deduplicated incident."""
    hit_count = increment_hit_count(incident_id)
    return HitResponse(hit_count=hit_count)


@router.post("/incidents/{incident_id}/event")
async def log_incident_event(incident_id: str, event: EventLog):
    """Log an arbitrary audit event for an incident."""
    log_event(incident_id, event.event_type, event.details_json or {})
    return {"logged": True}


@router.post("/incidents/{incident_id}/revert", response_model=RevertResponse)
async def revert_incident(incident_id: str):
    """Trigger git revert of last commit and restart victim_app."""
    supervisor = get_supervisor()

    # Get incident to find victim_app path
    incident = get_incident(incident_id)
    if not incident:
        raise HTTPException(status_code=404, detail="Incident not found")

    # Run git revert in victim_app
    victim_app_path = Path(__file__).parent.parent.parent / "victim_app"
    try:
        result = subprocess.run(
            ["git", "revert", "--no-edit", "HEAD"],
            cwd=str(victim_app_path),
            capture_output=True,
            text=True,
            timeout=30
        )

        if result.returncode != 0:
            # Revert failed
            log_event(incident_id, "REVERT_FAILED", {
                "stdout": result.stdout,
                "stderr": result.stderr,
                "returncode": result.returncode
            })
            return RevertResponse(reverted=False, status="REVERT_FAILED")

        # Restart victim_app
        restart_success = supervisor.restart(timeout=10)

        if restart_success:
            update_incident(incident_id, status="REVERTED")
            log_event(incident_id, "REVERTED", {"git_revert": "success"})
            return RevertResponse(reverted=True, status="REVERTED")
        else:
            log_event(incident_id, "REVERT_FAILED", {"restart": "failed"})
            return RevertResponse(reverted=False, status="RESTART_FAILED")

    except Exception as e:
        log_event(incident_id, "REVERT_FAILED", {"error": str(e)})
        return RevertResponse(reverted=False, status="ERROR")


@router.get("/incidents")
async def list_incidents_endpoint(limit: int = 50, status: Optional[str] = None):
    """List incidents for dashboard."""
    incidents = list_incidents(limit, status)
    return {"incidents": incidents}


@router.get("/incidents/{incident_id}")
async def get_incident_endpoint(incident_id: str):
    """Get full incident details."""
    incident = get_incident(incident_id)
    if not incident:
        raise HTTPException(status_code=404, detail="Incident not found")

    from tracker.db import get_events
    events = get_events(incident_id)

    return {
        "incident": incident,
        "events": events
    }


@router.get("/past-incidents/search")
async def search_past_incidents_endpoint(q: str, limit: int = 5):
    """Search past incidents knowledge base."""
    results = search_past_incidents(q, limit)
    return {"matches": results}


# Agent trigger configuration
KEY_GATEWAY_URL = os.environ.get("KEY_GATEWAY_URL", "http://127.0.0.1:8003")
BROKER_ADMIN_TOKEN = os.environ.get("BROKER_ADMIN_TOKEN")


@router.post("/incidents/{incident_id}/trigger-agent", response_model=AgentTriggerResponse)
async def trigger_agent(incident_id: str, request: AgentTriggerRequest):
    """Trigger the SOAR agent for an incident via key_gateway.

    Flow:
    1. Issue scoped key from broker for this incident_id
    2. Call agent/run with the scoped key
    3. Always revoke scoped key in finally block
    """
    incident = get_incident(incident_id)
    if not incident:
        raise HTTPException(status_code=404, detail="Incident not found")

    # Update incident status to IN_PROGRESS
    update_incident(incident_id, status="IN_PROGRESS")
    log_event(incident_id, "AGENT_TRIGGERED", {})

    # Step 1: Issue scoped key from broker
    scoped_key = None
    try:
        async with httpx.AsyncClient(timeout=30.0) as client:
            resp = await client.post(
                f"{KEY_GATEWAY_URL}/broker/issue",
                headers={"Authorization": f"Bearer {BROKER_ADMIN_TOKEN}"},
                json={"task_id": incident_id, "ttl_seconds": 300, "max_calls": 20}
            )
            if resp.status_code != 200:
                raise HTTPException(status_code=500, detail=f"Failed to issue scoped key: {resp.text}")
            issue_result = resp.json()
            scoped_key = issue_result["scoped_key"]
            log_event(incident_id, "SCOPED_KEY_ISSUED", {"key_id": issue_result["key_id"]})
            print(f"DEBUG: Successfully issued scoped key: {scoped_key}")
    except Exception as e:
        update_incident(incident_id, status="AGENT_ERROR")
        log_event(incident_id, "SCOPED_KEY_ISSUE_FAILED", {"error": str(e)})
        return AgentTriggerResponse(success=False, message=f"Failed to issue scoped key: {str(e)}", turns_used=0)

    # Step 2: Call agent/run with scoped key
    try:
        async with httpx.AsyncClient(timeout=180.0) as client:
            resp = await client.post(
                f"{KEY_GATEWAY_URL.replace('8003', '8002')}/agent/run",
                json={"incident_id": incident_id, "scoped_key": scoped_key, "max_turns": 15}
            )
            if resp.status_code != 200:
                raise HTTPException(status_code=500, detail=f"Agent run failed: {resp.text}")
            agent_result = resp.json()
            turns_used = agent_result.get("turns_used", 0)

            if agent_result.get("success"):
                update_incident(incident_id, status="SOAK_VERIFIED")
                log_event(incident_id, "AGENT_COMPLETED", {"turns_used": turns_used})
                return AgentTriggerResponse(success=True, message="Agent completed successfully", turns_used=turns_used)
            else:
                update_incident(incident_id, status="ESCALATED")
                log_event(incident_id, "AGENT_FAILED", {"message": agent_result.get("message")})
                return AgentTriggerResponse(success=False, message=agent_result.get("message", "Agent failed"), turns_used=turns_used)

    except Exception as e:
        update_incident(incident_id, status="AGENT_ERROR")
        log_event(incident_id, "AGENT_ERROR", {"error": str(e)})
        # Ensure revoke still happens
        try:
            if scoped_key:
                async with httpx.AsyncClient(timeout=10.0) as client:
                    await client.post(
                        f"{KEY_GATEWAY_URL}/broker/revoke",
                        headers={"Authorization": f"Bearer {BROKER_ADMIN_TOKEN}"},
                        json={"scoped_key": scoped_key}
                    )
        except Exception:
            pass
        return AgentTriggerResponse(success=False, message=f"Agent error: {str(e)}", turns_used=0)

    finally:
        # Step 3: Always revoke scoped key
        if scoped_key:
            try:
                async with httpx.AsyncClient(timeout=10.0) as client:
                    await client.post(
                        f"{KEY_GATEWAY_URL}/broker/revoke",
                        headers={"Authorization": f"Bearer {BROKER_ADMIN_TOKEN}"},
                        json={"scoped_key": scoped_key}
                    )
                log_event(incident_id, "SCOPED_KEY_REVOKED", {})
            except Exception as e:
                log_event(incident_id, "SCOPED_KEY_REVOKE_FAILED", {"error": str(e)})