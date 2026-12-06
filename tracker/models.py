from pydantic import BaseModel, Field
from typing import Optional, Dict, Any, List
from datetime import datetime


class IncidentCreate(BaseModel):
    fingerprint: str
    service: str
    endpoint: str
    method: str
    payload_json: Dict[str, Any]
    stack_trace: str
    metrics_snapshot_json: Optional[Dict[str, Any]] = None
    cooldown_seconds: int = 60


class IncidentResponse(BaseModel):
    incident_id: str
    status: str
    fingerprint: str


class CooldownResponse(BaseModel):
    in_cooldown: bool
    incident_id: Optional[str] = None
    active: bool = False
    expires_at: Optional[str] = None


class HitResponse(BaseModel):
    hit_count: int


class RevertResponse(BaseModel):
    reverted: bool
    status: str


class EventLog(BaseModel):
    incident_id: str
    event_type: str
    details_json: Optional[Dict[str, Any]] = None


class IncidentUpdate(BaseModel):
    status: Optional[str] = None
    playbook: Optional[str] = None
    root_cause: Optional[str] = None
    proposed_fix: Optional[str] = None
    git_diff: Optional[str] = None
    verification_proof: Optional[str] = None


class IncidentListItem(BaseModel):
    id: str
    fingerprint: str
    service: str
    endpoint: str
    method: str
    status: str
    playbook: Optional[str] = None
    hit_count: int
    created_at: str
    updated_at: str


class IncidentDetail(BaseModel):
    id: str
    fingerprint: str
    service: str
    endpoint: str
    method: str
    payload_json: Dict[str, Any]
    stack_trace: str
    metrics_snapshot_json: Optional[Dict[str, Any]] = None
    status: str
    playbook: Optional[str] = None
    root_cause: Optional[str] = None
    proposed_fix: Optional[str] = None
    git_diff: Optional[str] = None
    verification_proof: Optional[str] = None
    hit_count: int
    created_at: str
    updated_at: str


class EventItem(BaseModel):
    id: int
    incident_id: str
    event_type: str
    details_json: Optional[Dict[str, Any]] = None
    created_at: str


class PastIncident(BaseModel):
    id: int
    fingerprint: str
    title: str
    root_cause: str
    fix_summary: str
    git_diff: Optional[str] = None
    tags: Optional[str] = None
    is_decoy: int
    created_at: str


class DashboardMetrics(BaseModel):
    victim_app_health: str
    total_requests: int
    error_count: int
    error_rate_percent: float
    avg_latency_ms: float
    p95_latency_ms: float
    recent_incidents: List[IncidentListItem]


class ResetResponse(BaseModel):
    success: bool
    message: str


class AgentTriggerRequest(BaseModel):
    incident_id: str


class AgentTriggerResponse(BaseModel):
    success: bool
    message: str
    turns_used: int = 0