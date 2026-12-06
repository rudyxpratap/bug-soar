import subprocess
import sys
from pathlib import Path

def setup_n8n():
    """Download and prepare n8n workflow JSON."""
    project_root = Path(__file__).parent
    workflow_path = project_root / "n8n_workflow.json"

    # Define the workflow JSON
    workflow = {
        "name": "Bug-SOAR Orchestrator",
        "nodes": [
            {
                "parameters": {
                    "httpMethod": "POST",
                    "path": "bug-soar-error",
                    "options": {}
                },
                "name": "Webhook",
                "type": "n8n-nodes-base.webhook",
                "typeVersion": 1,
                "position": [250, 300],
                "webhookId": "bug-soar-webhook"
            },
            {
                "parameters": {
                    "url": "=http://localhost:8000/api/soar/cooldown/{{ $json[\"fingerprint\"] }}",
                    "options": {}
                },
                "name": "Check Cooldown",
                "type": "n8n-nodes-base.httpRequest",
                "typeVersion": 1,
                "position": [450, 300]
            },
            {
                "parameters": {
                    "conditions": {
                        "boolean": [
                            {
                                "value1": "={{ $json[\"in_cooldown\"] }}",
                                "value2": true
                            }
                        ]
                    }
                },
                "name": "In Cooldown?",
                "type": "n8n-nodes-base.if",
                "typeVersion": 1,
                "position": [650, 300]
            },
            {
                "parameters": {
                    "method": "POST",
                    "url": "=http://localhost:8000/api/soar/incidents/{{ $node[\"Check Cooldown\"].json[\"incident_id\"] }}/hit",
                    "options": {}
                },
                "name": "Hit Incident",
                "type": "n8n-nodes-base.httpRequest",
                "typeVersion": 1,
                "position": [850, 200]
            },
            {
                "parameters": {
                    "method": "POST",
                    "url": "http://localhost:8000/api/soar/incidents",
                    "bodyParametersUi": {
                        "parameter": [
                            { "name": "fingerprint", "value": "={{ $node[\"Webhook\"].json[\"fingerprint\"] }}" },
                            { "name": "service", "value": "={{ $node[\"Webhook\"].json[\"service\"] }}" },
                            { "name": "endpoint", "value": "={{ $node[\"Webhook\"].json[\"endpoint\"] }}" },
                            { "name": "method", "value": "={{ $node[\"Webhook\"].json[\"method\"] }}" },
                            { "name": "payload_json", "value": "={{ $node[\"Webhook\"].json[\"payload\"] }}" },
                            { "name": "stack_trace", "value": "={{ $node[\"Webhook\"].json[\"stack_trace\"] }}" },
                            { "name": "cooldown_seconds", "value": 60 }
                        ]
                    },
                    "options": {}
                },
                "name": "Create Incident",
                "type": "n8n-nodes-base.httpRequest",
                "typeVersion": 1,
                "position": [850, 400]
            },
            {
                "parameters": {
                    "command": "=python agent/runner.py --incident-id {{ $json[\"incident_id\"] }}"
                },
                "name": "Run SOAR Agent",
                "type": "n8n-nodes-base.executeCommand",
                "typeVersion": 1,
                "position": [1050, 400]
            }
        ],
        "connections": {
            "Webhook": { "main": [[{ "node": "Check Cooldown", "type": "main", "index": 0 }]] },
            "Check Cooldown": { "main": [[{ "node": "In Cooldown?", "type": "main", "index": 0 }]] },
            "In Cooldown?": {
                "main": [
                    [{ "node": "Hit Incident", "type": "main", "index": 0 }],
                    [{ "node": "Create Incident", "type": "main", "index": 0 }]
                ]
            },
            "Create Incident": { "main": [[{ "node": "Run SOAR Agent", "type": "main", "index": 0 }]] }
        }
    }

    with open(workflow_path, "w") as f:
        json.dump(workflow, f, indent=2)

    print(f"[*] Workflow JSON created at {workflow_path}")
    print("[*] To import: Run n8n, go to Workflows -> Import from File")

if __name__ == "__main__":
    import json
    setup_n8n()
