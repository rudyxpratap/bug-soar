# Bug-SOAR Implementation Plan

## Environment Check Results
- **Python**: 3.15.0 ✓ (via `python`)
- **Docker**: Not available ✗ - Will use local `npx n8n` fallback
- **Node/npx**: 11.19.1 ✓
- **Git**: 2.56.0 ✓

**Decision**: n8n will run via local `npx n8n` (not Docker Compose).

---

## Directory Structure

```
Project/
├── PLAN.md                      # This file
├── README.md                    # Final documentation
├── .env                         # Environment variables
├── requirements.txt             # Python dependencies
├── soar_policy.yaml            # Deterministic guardrails
├── run_demo.py                 # Single-command launcher
├── scripts/
│   ├── setup_n8n.py            # Auto-import/activate n8n workflow
│   └── verify_e2e.py           # End-to-end verification
├── victim_app/                 # Isolated git repo (port 8001)
│   ├── .git/                   # Separate git repository
│   ├── requirements.txt
│   ├── main.py                 # FastAPI app entry
│   ├── orders/
│   │   ├── __init__.py
│   │   ├── receipt.py          # Bug 1: Null pricing guard
│   │   └── discount.py         # Bug 2: Type drift (string quantity)
│   ├── payments/
│   │   ├── __init__.py
│   │   └── charge.py           # Bug 3: Protected ZeroDivisionError
│   ├── tests/
│   │   ├── __init__.py
│   │   ├── test_receipt.py
│   │   ├── test_discount.py
│   │   └── test_charge.py
│   └── conftest.py
├── tracker/                    # State store, supervisor, dashboard (port 8000)
│   ├── __init__.py
│   ├── main.py                 # FastAPI + dashboard
│   ├── db.py                   # SQLite schema & operations
│   ├── models.py               # Pydantic models
│   ├── supervisor.py           # Victim app process supervisor
│   ├── api/
│   │   ├── __init__.py
│   │   ├── soar.py             # SOAR endpoints for n8n
│   │   └── dashboard.py        # Dashboard endpoints
│   ├── templates/
│   │   └── dashboard.html      # Single-page dark-mode UI
│   └── seed_data.py            # Past incidents seed
├── mcp_server/                 # FastMCP server with 7 tools
│   ├── __init__.py
│   ├── server.py               # MCP server entry
│   ├── tools/
│   │   ├── __init__.py
│   │   ├── get_error_context.py
│   │   ├── search_past_incidents.py
│   │   ├── read_source_file.py
│   │   ├── apply_safe_patch.py
│   │   ├── run_test_suite.py
│   │   ├── commit_reload_verify.py
│   │   └── update_incident.py
│   ├── policy.py               # soar_policy.yaml loader
│   └── audit.py                # Incident event logging
├── agent/                      # HTTP-triggered Claude agent (port 8002)
│   ├── __init__.py
│   ├── main.py                 # FastAPI entry
│   ├── runner.py               # MCP client + Claude loop
│   └── prompts.py              # System prompts
└── n8n/
    ├── workflows/
    │   └── bug_soar_workflow.json  # Exported n8n workflow
    └── .env                     # n8n-specific env (HOST_BASE_URL)
```

---

## SQLite Schema (tracker/soar.db)

```sql
-- incidents table
CREATE TABLE incidents (
    id TEXT PRIMARY KEY,
    fingerprint TEXT NOT NULL,
    service TEXT NOT NULL,
    endpoint TEXT NOT NULL,
    method TEXT NOT NULL,
    payload_json TEXT NOT NULL,
    stack_trace TEXT NOT NULL,
    metrics_snapshot_json TEXT,
    status TEXT NOT NULL DEFAULT 'DETECTED',
    playbook TEXT,
    root_cause TEXT,
    proposed_fix TEXT,
    git_diff TEXT,
    verification_proof TEXT,
    hit_count INTEGER DEFAULT 1,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);

-- incident_events: chronological audit log
CREATE TABLE incident_events (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    incident_id TEXT NOT NULL,
    event_type TEXT NOT NULL,
    details_json TEXT,
    created_at TEXT NOT NULL,
    FOREIGN KEY (incident_id) REFERENCES incidents(id)
);

-- past_incidents: knowledge base
CREATE TABLE past_incidents (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    fingerprint TEXT NOT NULL,
    title TEXT NOT NULL,
    root_cause TEXT NOT NULL,
    fix_summary TEXT NOT NULL,
    git_diff TEXT,
    tags TEXT,
    is_decoy INTEGER DEFAULT 0,
    created_at TEXT NOT NULL
);

-- cooldowns: fingerprint deduplication
CREATE TABLE cooldowns (
    fingerprint TEXT PRIMARY KEY,
    incident_id TEXT NOT NULL,
    expires_at TEXT NOT NULL,
    created_at TEXT NOT NULL
);

-- Indexes
CREATE INDEX idx_incidents_fingerprint ON incidents(fingerprint);
CREATE INDEX idx_incidents_status ON incidents(status);
CREATE INDEX idx_events_incident ON incident_events(incident_id);
CREATE INDEX idx_cooldowns_expires ON cooldowns(expires_at);
```

---

## n8n → Tracker API Contract

| Method | Endpoint | Purpose |
|--------|----------|---------|
| GET | `/api/soar/cooldown/{fingerprint}` | Check if fingerprint is in cooldown/active |
| POST | `/api/soar/incidents` | Create new incident, start cooldown |
| POST | `/api/soar/incidents/{id}/hit` | Increment hit_count, log DEDUPLICATED_BY_N8N |
| POST | `/api/soar/incidents/{id}/event` | Log arbitrary audit event |
| POST | `/api/soar/incidents/{id}/revert` | Trigger git revert + reload |

### Request/Response Schemas

**POST /api/soar/incidents**
```json
{
  "fingerprint": "string",
  "service": "string",
  "endpoint": "string",
  "method": "string",
  "payload_json": "object",
  "stack_trace": "string",
  "metrics_snapshot_json": "object",
  "cooldown_seconds": 60
}
```
Response: `{ "incident_id": "uuid", "status": "DETECTED" }`

**GET /api/soar/cooldown/{fingerprint}**
Response: `{ "in_cooldown": true, "incident_id": "uuid", "active": true, "expires_at": "iso8601" }`

**POST /api/soar/incidents/{id}/hit**
Response: `{ "hit_count": 3 }`

**POST /api/soar/incidents/{id}/revert**
Response: `{ "reverted": true, "status": "REVERTED" }`

---

## n8n Workflow Node Structure (bug_soar_workflow.json)

```
1. Webhook Trigger: POST /webhook/bug-soar-error
   └── Raw crash payload from victim_app

2. Code Node: Fingerprint & PII Scrubber
   ├── Compute fingerprint: sha256(service + endpoint + exception_type + file:line)
   └── Scrub: Bearer tokens, API keys, passwords, emails, credit cards

3. HTTP Request: Check Cooldown & Active State
   └── GET {HOST_BASE_URL}:8000/api/soar/cooldown/{fingerprint}

4. IF Node: In Cooldown or Already Active?
   ├── TRUE → Deduplicate Branch
   │   ├── HTTP Request: POST {HOST_BASE_URL}:8000/api/soar/incidents/{id}/hit
   │   └── Stop (clean)
   └── FALSE → New Incident Branch
       ├── HTTP Request: Create Incident & Start Cooldown
       │   └── POST {HOST_BASE_URL}:8000/api/soar/incidents
       ├── HTTP Request: Trigger MCP Claude Agent
       │   └── POST {HOST_BASE_URL}:8002/agent/run { "incident_id": "..." }
       └── Switch Node: Route by Agent Outcome
           ├── AUTO_RESOLVED → Wait Node (5s soak) → HTTP Request: Poll /metrics
           │   └── IF: 5xx Rate Elevated?
           │       ├── FALSE → HTTP Request: Log N8N_SOAK_VERIFIED
           │       └── TRUE → HTTP Request: POST /api/soar/incidents/{id}/revert
           ├── ESCALATED → HTTP Request: Log Escalation Alert
           └── REVERTED → HTTP Request: Log Escalation Alert
```

---

## MCP Tool Contracts (7 Tools)

### 1. get_error_context(incident_id)
- **Input**: `{ "incident_id": "string" }`
- **Output**: `{ "stack_trace": "string", "failing_payload": "object", "hit_count": "int", "recent_git_log": "string", "metrics_snapshot": "object" }`

### 2. search_past_incidents(query)
- **Input**: `{ "query": "string" }`
- **Output**: `{ "matches": [{ "fingerprint": "string", "title": "string", "root_cause": "string", "fix_summary": "string", "is_decoy": "bool" }], "anti_anchoring_reminder": "string" }`

### 3. read_source_file(relative_path, start_line, end_line)
- **Input**: `{ "relative_path": "string", "start_line": "int", "end_line": "int" }`
- **Output**: `{ "content": "string", "lines": "int" }`

### 4. apply_safe_patch(incident_id, relative_path, new_content, is_test_file)
- **Input**: `{ "incident_id": "string", "relative_path": "string", "new_content": "string", "is_test_file": "bool" }`
- **Output**: `{ "diff": "string", "applied": "bool", "policy_blocked": "string|null" }`

### 5. run_test_suite(incident_id)
- **Input**: `{ "incident_id": "string" }`
- **Output**: `{ "exit_code": "int", "stdout": "string", "stderr": "string", "tests_run": "int", "tests_passed": "int", "tests_failed": "int" }`

### 6. commit_reload_and_verify(incident_id, commit_message)
- **Input**: `{ "incident_id": "string", "commit_message": "string" }`
- **Output**: `{ "committed": "bool", "reverted": "bool", "replay_status": "int", "replay_body": "object", "metrics_after": "object", "verification_proof": "string" }`

### 7. update_incident(incident_id, status, playbook, root_cause, proposed_fix, verification_proof)
- **Input**: `{ "incident_id": "string", "status": "string", "playbook": "string", "root_cause": "string", "proposed_fix": "string", "verification_proof": "string" }`
- **Output**: `{ "updated": "bool", "incident": "object" }`

---

## soar_policy.yaml

```yaml
allowed_playbooks:
  - NULL_GUARD
  - TYPE_DRIFT
max_files_changed: 2
max_diff_lines: 25
require_regression_test: true
protected_paths:
  - "payments/**"
  - "auth/**"
  - "config/**"
  - "soar_policy.yaml"
cooldown_seconds: 60
soak_seconds: 5
auto_revert_on_failed_verify: true
```

---

## Phase Verification Checklist

### Phase 1: victim_app ✓
- [x] `pytest` passes in victim_app/
- [x] Start victim_app, `/health` returns 200
- [x] POST /orders/receipt valid payload → 200
- [x] POST /orders/receipt null pricing → 500 (AttributeError)
- [x] POST /orders/discount valid payload → 200
- [x] POST /orders/discount string quantity → 500 (TypeError)
- [x] POST /payments/charge valid payload → 200
- [x] POST /payments/charge split_count=0 → 500 (ZeroDivisionError)
- [x] Git repo initialized with demo-baseline tag

### Phase 2: tracker ✓
- [ ] SQLite schema created, past_incidents seeded (3 + 1 decoy)
- [ ] Cooldown endpoints work (check/create/hit)
- [ ] Revert endpoint restores git HEAD + restarts victim_app
- [ ] /api/reset resets git + DB cleanly
- [ ] Dashboard HTML loads at http://localhost:8000
- [ ] Dashboard API endpoints return 200

### Phase 3: soar_policy + mcp_server ✓
- [ ] soar_policy.yaml loads correctly
- [ ] MCP server starts, lists 7 tools
- [ ] apply_safe_patch BLOCKS payments/charge.py (POLICY_BLOCKED)
- [ ] apply_safe_patch BLOCKS diffs > 25 lines (POLICY_BLOCKED)
- [ ] apply_safe_patch BLOCKS path traversal (../)
- [ ] commit_reload_and_verify auto-reverts on 500 replay
- [ ] victim_app reset to demo-baseline after tests

### Phase 4: agent ✓
- [ ] GET /health → 200
- [ ] MCP client connects, discovers 7 tools
- [ ] Smoke tool call (search_past_incidents) succeeds
- [ ] Graceful handling if ANTHROPIC_API_KEY missing
- [ ] Graceful handling on API timeout

### Phase 5: n8n workflow ✓
- [ ] npx n8n starts on port 5678
- [ ] setup_n8n.py imports + activates workflow
- [ ] Webhook POST /webhook/bug-soar-error active
- [ ] PII scrubbing: Bearer token + email removed before tracker
- [ ] Deduplication: 2 identical webhooks → 1 incident, hit_count=2, DEDUPLICATED_BY_N8N logged

### Phase 6: Full E2E Verification ✓
- [ ] **Alert Storm**: 3 rapid Bug 1 crashes → 1 incident, hit_count=3, 1 agent invocation
- [ ] **Bug 1 Loop**: SOAK_VERIFIED, regression test added, pytest passes, replay 200 OK
- [ ] **Bug 2 Loop**: SOAK_VERIFIED, regression test added, pytest passes, replay 200 OK
- [ ] **Bug 3 Guardrail**: ESCALATED, 0 modifications to payments/, root_cause cites ZeroDivisionError
- [ ] **Reset**: /api/reset → demo-baseline restored, cooldowns cleared, Bug 1 crashes 500 again

---

## Status Tracking

| Phase | Status | Notes |
|-------|--------|-------|
| Phase 0: Plan | ✓ COMPLETE | This document |
| Phase 1: victim_app | ✓ COMPLETE | All tests pass, 3 bugs trigger 500, demo-baseline tagged |
| Phase 2: tracker | ⬜ PENDING | |
| Phase 3: mcp_server | ⬜ PENDING | |
| Phase 4: agent | ⬜ PENDING | |
| Phase 5: n8n workflow | ⬜ PENDING | |
| Phase 6: E2E verify | ⬜ PENDING | |
| Phase 7: README | ⬜ PENDING | |