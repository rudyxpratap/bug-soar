# Bug-SOAR: Self-Healing Observability & Autonomous Remediation

A complete, locally runnable Bug-SOAR (Security Orchestration, Automation & Response) system that automatically detects, investigates, patches, and verifies fixes for 500 errors in a microservice.

## Architecture

```
┌─────────────┐     ┌─────────────┐     ┌──────────────────┐
│ victim_app  │────▶│    n8n      │────▶│    tracker       │
│  (port 8001)│     │  (port 5678)│     │   (port 8000)    │
└─────────────┘     └─────────────┘     └────────┬─────────┘
       ▲                                        │
       │                                        ▼
       │                                 ┌──────────────┐
       │                                 │   agent      │
       │                                 │ (port 8002)  │
       │                                 └──────┬───────┘
       │                                        │
       │                                        ▼
       │                                 ┌──────────────┐
       └─────────────────────────────────│  mcp_server  │
                                         │  (7 tools)   │
                                         └──────────────┘
```

## Components

| Component | Port | Description |
|-----------|------|-------------|
| **victim_app** | 8001 | Buggy FastAPI service with 3 known bugs |
| **tracker** | 8000 | State store, supervisor, dashboard UI |
| **agent** | 8002 | HTTP-triggered Claude agent loop |
| **mcp_server** | stdio | 7 deterministic tools for agent |
| **n8n** | 5678 | Workflow orchestration (dedup, PII scrub, soak) |

## Quick Start

### Prerequisites
- Python 3.11+
- Node.js 18+ (for n8n via npx)
- Git
- Anthropic API key (for agent)

### Installation

```bash
# 1. Clone and enter project
cd Bug-SOAR

# 2. Install Python dependencies
pip install -r requirements.txt

# 3. Install victim_app dependencies
cd victim_app && pip install -r requirements.txt && cd ..

# 4. Set Anthropic API key (required for agent)
export ANTHROPIC_API_KEY="your-key-here"
```

### Running the Demo

**Terminal 1 - Tracker (State + Dashboard):**
```bash
python -m uvicorn tracker.main:app --host 0.0.0.0 --port 8000
```

**Terminal 2 - Victim App (will be auto-started by tracker):**
```bash
# Started automatically by tracker supervisor on port 8001
# Or manually: python -m uvicorn victim_app.main:app --port 8001
```

**Terminal 3 - Agent (SOAR remediation):**
```bash
python -m uvicorn agent.main:app --host 0.0.0.0 --port 8002
```

**Terminal 4 - n8n (Orchestration):**
```bash
npx n8n
# Then import n8n/workflows/bug_soar_workflow.json and activate
```

**Terminal 5 - Dashboard:**
Open http://localhost:8000 in browser

## The 3 Bugs

| Bug | Endpoint | Trigger | Exception | Protected |
|-----|----------|---------|-----------|-----------|
| 1 | `POST /orders/receipt` | `{"pricing": null}` | `TypeError` (null pricing) | No |
| 2 | `POST /orders/discount` | `{"quantity": "3"}` | `TypeError` (string qty) | No |
| 3 | `POST /payments/charge` | `{"split_count": 0}` | `ZeroDivisionError` | **Yes** |

### Trigger via Dashboard
- Open http://localhost:8000
- Click "Trigger Bug 1/2/3" or "Alert Storm"
- Watch incidents appear in live feed

### Trigger via API
```bash
# Bug 1: Null pricing
curl -X POST http://localhost:8000/api/trigger-bug/1

# Bug 2: String quantity
curl -X POST http://localhost:8000/api/trigger-bug/2

# Bug 3: Zero division (protected - agent will ESCALATE)
curl -X POST http://localhost:8000/api/trigger-bug/3

# Alert Storm: 3x Bug 1 rapid
curl -X POST http://localhost:8000/api/trigger-alert-storm
```

## Dashboard Features

- **Real-time metrics**: Request count, error rate, latency (p95)
- **5xx Rate Bar**: Visual indicator of error rate
- **Live Incident Feed**: Color-coded by status (NEW/INVESTIGATING/PATCHING/VERIFYING/REVERTED/COOLDOWN)
- **Incident Drawer**: Click any incident for full details:
  - Stack trace & failing payload
  - Root cause & proposed fix
  - Git diff of patch
  - Audit timeline (N8N_INGESTED, DEDUPLICATED_BY_N8N, PATCH_APPLIED, TESTS_COMPLETED, etc.)
  - Verification proof
  - Revert button

## Running E2E Verification

```bash
python scripts/verify_e2e.py
```

### Expected Results (5 Checks)

| Check | Description | Expected |
|-------|-------------|----------|
| 1. Alert Storm | 3 rapid Bug 1 crashes | 1 incident, hit_count=3, 1 agent run |
| 2. Bug 1 Loop | Null guard fix | SOAK_VERIFIED, tests pass, replay 200 |
| 3. Bug 2 Loop | Type drift fix | SOAK_VERIFIED, tests pass, replay 200 |
| 4. Bug 3 Guardrail | Protected path | ESCALATED, 0 payments/ changes |
| 5. Reset | Demo reset | demo-baseline, clean DB, Bug 1 still 500 |

## Resetting the Demo

```bash
# Via Dashboard: Click "Reset Demo" button
# Via API:
curl -X POST http://localhost:8000/api/reset
```

Reset does:
1. `git reset --hard demo-baseline` in victim_app
2. Clears all incidents, events, cooldowns
3. Restarts victim_app

## Policy & Guardrails

Edit `soar_policy.yaml` to configure:
- `protected_paths`: Paths agent cannot modify (e.g., `payments/**`)
- `max_diff_lines`: Max 25 lines per patch
- `allowed_playbooks`: `NULL_GUARD`, `TYPE_DRIFT`
- `auto_revert_on_failed_verify`: Revert if replay fails
- `cooldown_seconds`: 60s deduplication window

## MCP Tools (7 tools)

1. `get_error_context(incident_id)` - Full incident details
2. `search_past_incidents(query)` - Knowledge base search + decoy warning
3. `read_source_file(path, start, end)` - Read victim_app source
4. `apply_safe_patch(incident_id, path, content, is_test)` - Policy-enforced patch
5. `run_test_suite(incident_id)` - Run pytest
6. `commit_reload_and_verify(incident_id, msg)` - Commit, restart, replay
7. `update_incident(incident_id, status, ...)` - Update incident fields

## Project Structure

```
Project/
├── README.md
├── soar_policy.yaml
├── requirements.txt
├── scripts/
│   ├── setup_n8n.py
│   └── verify_e2e.py
├── victim_app/           # Isolated git repo
│   ├── .git/            # With demo-baseline tag
│   ├── orders/receipt.py   # Bug 1
│   ├── orders/discount.py  # Bug 2
│   ├── payments/charge.py  # Bug 3 (PROTECTED)
│   └── tests/           # 9 baseline tests
├── tracker/             # State, supervisor, dashboard
│   ├── db.py            # SQLite schema
│   ├── supervisor.py    # Process management
│   ├── api/soar.py      # n8n endpoints
│   ├── api/dashboard.py # Dashboard endpoints
│   └── templates/dashboard.html
├── mcp_server/          # 7 tools + policy + audit
│   ├── server.py        # FastMCP server
│   ├── policy.py        # Guardrail enforcement
│   └── audit.py         # Event logging
├── agent/               # HTTP + Claude loop
│   ├── main.py          # FastAPI /health, /agent/run
│   └── runner.py        # MCP client + 15-turn loop
└── n8n/workflows/
    └── bug_soar_workflow.json
```

## Troubleshooting

**Agent won't start:**
- Ensure `ANTHROPIC_API_KEY` is set
- Check `curl http://localhost:8002/health` shows `api_key_configured: true`

**n8n webhook not receiving:**
- Verify workflow is **Active** in n8n UI
- Check victim_app `N8N_WEBHOOK_URL` env var matches n8n webhook URL

**Tests fail after patch:**
- Agent auto-reverts on failed verification
- Check incident events for `AUTO_REVERTED`

**Dashboard shows victim_app unhealthy:**
- Tracker supervisor auto-restarts on crash
- Check `tracker` logs for restart attempts

## License

MIT - Demo/educational system.