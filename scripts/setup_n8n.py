import json
import subprocess
import sys
from pathlib import Path

def setup_n8n():
    """Import and activate n8n workflow."""
    project_root = Path(__file__).parent.parent
    workflow_path = project_root / "n8n" / "workflows" / "bug_soar_workflow.json"

    if not workflow_path.exists():
        print(f"[!] Workflow not found at {workflow_path}")
        return

    with open(workflow_path, "r") as f:
        workflow = json.load(f)

    print(f"[*] Workflow loaded: {workflow['name']}")
    print("[*] To import manually:")
    print("    1. Start n8n: npx n8n")
    print("    2. Open http://localhost:5678")
    print("    3. Go to Workflows > Import from File")
    print(f"    4. Select: {workflow_path}")
    print("    5. Activate the workflow")
    print()
    print("[*] Webhook URL will be: http://localhost:5678/webhook/bug-soar-error")
    print("[*] Set N8N_WEBHOOK_URL env var to this URL in victim_app")

if __name__ == "__main__":
    setup_n8n()