from fastapi import APIRouter, HTTPException
from typing import Dict, Any, List, Optional
import requests
import uuid
from datetime import datetime
import asyncio

from tracker.db import list_incidents, get_incident, get_events, reset_database, create_incident, update_incident, check_cooldown, increment_hit_count
from tracker.supervisor import get_supervisor
from tracker.models import ResetResponse, DashboardMetrics, IncidentListItem

router = APIRouter(prefix="/api", tags=["dashboard"])

# Lock per fingerprint to prevent race conditions in dedupe
_fingerprint_locks: Dict[str, asyncio.Lock] = {}
_locks_lock = asyncio.Lock()

async def _get_fingerprint_lock(fingerprint: str) -> asyncio.Lock:
    """Get or create a lock for a specific fingerprint."""
    async with _locks_lock:
        if fingerprint not in _fingerprint_locks:
            _fingerprint_locks[fingerprint] = asyncio.Lock()
        return _fingerprint_locks[fingerprint]


@router.get("/dashboard/metrics", response_model=DashboardMetrics)
async def get_dashboard_metrics():
    """Get combined metrics for dashboard."""
    supervisor = get_supervisor()

    # Get victim_app metrics
    victim_metrics = supervisor.get_metrics() or {}
    victim_health = "healthy" if supervisor.is_running() else "unhealthy"

    # Get recent incidents
    recent = list_incidents(limit=20)
    incident_items = [
        IncidentListItem(
            id=inc["id"],
            fingerprint=inc["fingerprint"],
            service=inc["service"],
            endpoint=inc["endpoint"],
            method=inc["method"],
            status=inc["status"],
            playbook=inc.get("playbook"),
            hit_count=inc["hit_count"],
            created_at=inc["created_at"],
            updated_at=inc["updated_at"]
        ) for inc in recent
    ]

    return DashboardMetrics(
        victim_app_health=victim_health,
        total_requests=victim_metrics.get("total_requests", 0),
        error_count=victim_metrics.get("error_count", 0),
        error_rate_percent=victim_metrics.get("error_rate_percent", 0),
        avg_latency_ms=victim_metrics.get("avg_latency_ms", 0),
        p95_latency_ms=victim_metrics.get("p95_latency_ms", 0),
        recent_incidents=incident_items
    )


@router.post("/reset", response_model=ResetResponse)
async def reset_demo():
    """Reset demo: restore victim_app to demo-baseline, clear DB, restart."""
    import subprocess
    from pathlib import Path

    victim_app_path = Path(__file__).parent.parent.parent / "victim_app"

    try:
        # 1. Reset victim_app git repo to demo-baseline
        result = subprocess.run(
            ["git", "reset", "--hard", "demo-baseline"],
            cwd=str(victim_app_path),
            capture_output=True,
            text=True,
            timeout=30
        )

        if result.returncode != 0:
            return ResetResponse(
                success=False,
                message=f"Git reset failed: {result.stderr}"
            )

        # 2. Clear database (incidents, events, cooldowns)
        reset_database()

        # 3. Restart victim_app
        supervisor = get_supervisor()
        restart_success = supervisor.restart(timeout=10)

        if not restart_success:
            return ResetResponse(
                success=False,
                message="Git reset succeeded but victim_app restart failed"
            )

        return ResetResponse(
            success=True,
            message="Demo reset complete: victim_app at demo-baseline, DB cleared, service restarted"
        )

    except Exception as e:
        return ResetResponse(success=False, message=f"Reset failed: {str(e)}")


async def _create_fallback_incident(bug_id: int, endpoint: str, payload: dict, result: dict):
    """Create incident directly in tracker when n8n is not available.
    Handles deduplication: if cooldown exists, increments hit_count instead of creating new incident.
    Uses per-fingerprint lock to prevent race conditions."""
    import json
    import hashlib

    # Compute fingerprint (simplified)
    exception_type = "TypeError" if bug_id in (1, 2) else "ZeroDivisionError"
    stack_trace = f"File \"{endpoint.split('/')[1]}/{endpoint.split('/')[2]}.py\", line 18"
    fp_raw = f"victim_app|{endpoint}|{exception_type}|{endpoint.split('/')[1]}/{endpoint.split('/')[2]}.py:18"
    fingerprint = hashlib.sha256(fp_raw.encode()).hexdigest()[:32]

    # Acquire lock for this fingerprint to prevent race conditions
    lock = await _get_fingerprint_lock(fingerprint)
    async with lock:
        try:
            # Check cooldown (simulates n8n dedupe check)
            cooldown = check_cooldown(fingerprint)
            if cooldown.get("in_cooldown") and cooldown.get("incident_id"):
                # Increment hit count on existing incident
                new_count = increment_hit_count(cooldown["incident_id"])
                return cooldown["incident_id"]

            # Create new incident
            inc = create_incident(
                fingerprint=fingerprint,
                service="victim_app",
                endpoint=endpoint,
                method="POST",
                payload_json=payload,
                stack_trace=f"{exception_type}: {result.get('body', 'Error')}",
                metrics_snapshot={},
                cooldown_seconds=60
            )
            return inc.get("incident_id") if isinstance(inc, dict) else None
        except Exception:
            return None


@router.post("/trigger-bug/{bug_id}")
async def trigger_bug(bug_id: int):
    """Trigger a specific bug for demo purposes."""
    supervisor = get_supervisor()
    if not supervisor.is_running():
        raise HTTPException(status_code=503, detail="victim_app not running")

    bugs = {
        1: {
            "endpoint": "/orders/receipt",
            "payload": {"order_id": "bug1_test", "items": [], "pricing": None},
            "description": "Bug 1: Null pricing on free order"
        },
        2: {
            "endpoint": "/orders/discount",
            "payload": {"product_id": "bug2_test", "quantity": "3", "discount_percent": 10.0},
            "description": "Bug 2: String quantity type drift"
        },
        3: {
            "endpoint": "/payments/charge",
            "payload": {"amount": 100.0, "currency": "USD", "split_count": 0},
            "description": "Bug 3: Protected ZeroDivisionError"
        }
    }

    if bug_id not in bugs:
        raise HTTPException(status_code=404, detail=f"Bug {bug_id} not found. Valid: 1, 2, 3")

    bug = bugs[bug_id]
    result = supervisor.replay_request("POST", bug["endpoint"], bug["payload"])

    # Create incident in tracker for agent to process (fallback when n8n not running)
    incident_id = await _create_fallback_incident(bug_id, bug["endpoint"], bug["payload"], result)

    return {
        "bug_id": bug_id,
        "description": bug["description"],
        "endpoint": bug["endpoint"],
        "payload": bug["payload"],
        "result": result,
        "incident_id": incident_id
    }


@router.post("/trigger-alert-storm")
async def trigger_alert_storm():
    """Trigger 3 rapid Bug 1 crashes to test deduplication."""
    supervisor = get_supervisor()
    if not supervisor.is_running():
        raise HTTPException(status_code=503, detail="victim_app not running")

    results = []
    incident_id = None
    for i in range(3):
        result = supervisor.replay_request("POST", "/orders/receipt", {
            "order_id": f"storm_{i}",
            "items": [],
            "pricing": None
        })
        results.append(result)
        # Create incident for each (dedupe logic in _create_fallback_incident handles hit_count)
        incident_id = await _create_fallback_incident(1, "/orders/receipt", {"order_id": f"storm_{i}", "items": [], "pricing": None}, result)

    # Re-fetch the incident to get the final hit_count after all deduplication
    final_incident = None
    if incident_id:
        final_incident = get_incident(incident_id)

    return {
        "triggered": 3,
        "results": results,
        "incident_id": incident_id,
        "hit_count": final_incident["hit_count"] if final_incident else 1,
        "expected": "n8n should deduplicate to 1 incident with hit_count=3"
    }