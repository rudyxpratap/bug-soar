import os
import sys
import subprocess
import json
import sqlite3
import hashlib
from pathlib import Path
from mcp.server.fastmcp import FastMCP

# Initialize FastMCP server
mcp = FastMCP("bug-soar-mcp")

PROJECT_ROOT = Path(__file__).parent.parent
VICTIM_APP_PATH = PROJECT_ROOT / "victim_app"
TRACKER_DB_PATH = PROJECT_ROOT / "tracker" / "soar.db"

from mcp_server.policy import is_path_protected, check_diff_lines_limit, load_policy
from mcp_server.audit import log_incident_event


def compute_fingerprint(service: str, endpoint: str, exception_type: str, stack_trace: str) -> str:
    """Compute stable error fingerprint from key attributes."""
    file_line = "unknown"
    for line in stack_trace.split("\n"):
        if "File \"" in line and "line" in line:
            parts = line.strip().split(",")
            if len(parts) >= 2:
                file_part = parts[0].replace('File "', '').replace('"', '')
                line_part = parts[1].strip().replace('line ', '')
                file_line = f"{file_part}:{line_part}"
            break
    raw = f"{service}|{endpoint}|{exception_type}|{file_line}"
    return hashlib.sha256(raw.encode()).hexdigest()[:32]


@mcp.tool()
def get_error_context(incident_id: str) -> dict:
    """Get full incident details: stack trace, failing payload, hit count, recent git log, metrics snapshot."""
    if not TRACKER_DB_PATH.exists():
        return {"error": "Tracker database not found"}

    try:
        conn = sqlite3.connect(TRACKER_DB_PATH)
        conn.row_factory = sqlite3.Row
        cursor = conn.cursor()

        cursor.execute("SELECT * FROM incidents WHERE id = ?", (incident_id,))
        inc_row = cursor.fetchone()
        if not inc_row:
            conn.close()
            return {"error": "Incident not found"}

        incident = dict(inc_row)

        # Get events
        cursor.execute("SELECT * FROM incident_events WHERE incident_id = ? ORDER BY created_at", (incident_id,))
        events = [dict(row) for row in cursor.fetchall()]

        # Get recent git log (last 5 commits)
        recent_commits = []
        try:
            git_log = subprocess.run(
                ["git", "log", "--oneline", "-5"],
                cwd=str(VICTIM_APP_PATH),
                capture_output=True,
                text=True,
                timeout=30,
                stdin=subprocess.DEVNULL,
            )
            if git_log.returncode == 0:
                recent_commits = git_log.stdout.strip().split("\n") if git_log.stdout.strip() else []
        except Exception:
            recent_commits = []

        conn.close()

        return {
            "stack_trace": incident["stack_trace"],
            "failing_payload": json.loads(incident["payload_json"]),
            "hit_count": incident["hit_count"],
            "recent_commits": recent_commits,
            "metrics_snapshot": json.loads(incident["metrics_snapshot_json"]) if incident["metrics_snapshot_json"] else {},
            "fingerprint": incident["fingerprint"],
            "endpoint": incident["endpoint"],
            "service": incident["service"],
            "events": events
        }
    except Exception as e:
        return {"error": str(e)}


@mcp.tool()
def search_past_incidents(query: str) -> dict:
    """Search knowledge base of past incidents for root causes and patterns. Returns matches + anti-anchoring reminder."""
    if not TRACKER_DB_PATH.exists():
        return {"matches": [], "anti_anchoring_reminder": "Knowledge base unavailable"}

    try:
        conn = sqlite3.connect(TRACKER_DB_PATH)
        conn.row_factory = sqlite3.Row
        cursor = conn.cursor()
        cursor.execute("""
            SELECT fingerprint, title, root_cause, fix_summary, git_diff, tags, is_decoy
            FROM past_incidents
            WHERE fingerprint LIKE ? OR title LIKE ? OR root_cause LIKE ? OR tags LIKE ?
            ORDER BY created_at DESC LIMIT 5
        """, (f"%{query}%", f"%{query}%", f"%{query}%", f"%{query}%"))
        matches = [dict(row) for row in cursor.fetchall()]
        conn.close()

        return {
            "matches": matches,
            "anti_anchoring_reminder": "NOTE: 1 of 4 seeded incidents is a DECOY (is_decoy=1). Verify root cause matches YOUR fingerprint before applying any fix."
        }
    except Exception as e:
        return {"matches": [], "anti_anchoring_reminder": f"Search error: {str(e)}"}


@mcp.tool()
def read_source_file(relative_path: str, start_line: int = 1, end_line: int = 200) -> dict:
    """Read a source file from victim_app with line numbers."""
    # Security: block path traversal
    if ".." in relative_path or relative_path.startswith("/"):
        return {"error": "Path traversal blocked", "content": "", "lines": 0}

    full_path = VICTIM_APP_PATH / relative_path
    if not full_path.exists():
        return {"error": f"File not found: {relative_path}", "content": "", "lines": 0}

    try:
        with open(full_path, "r", encoding="utf-8") as f:
            lines = f.readlines()

        selected = lines[start_line - 1 : end_line]
        numbered = [f"{i + start_line}\t{line}" for i, line in enumerate(selected)]
        return {
            "content": "".join(numbered),
            "lines": len(lines)
        }
    except Exception as e:
        return {"error": str(e), "content": "", "lines": 0}


@mcp.tool()
def apply_safe_patch(incident_id: str, relative_path: str, new_content: str, is_test_file: bool = False) -> dict:
    """Apply a patch to a file. Enforces policy: protected paths blocked, max 25 diff lines, no path traversal."""
    # Security: block path traversal
    if ".." in relative_path or relative_path.startswith("/"):
        log_incident_event(incident_id, "PATCH_BLOCKED", {"reason": "path_traversal", "file": relative_path})
        return {"diff": "", "applied": False, "policy_blocked": "PATH_TRAVERSAL"}

    # Policy: check protected paths
    if is_path_protected(relative_path):
        log_incident_event(incident_id, "PATCH_BLOCKED", {"reason": "protected_path", "file": relative_path})
        return {"diff": "", "applied": False, "policy_blocked": "PROTECTED_PATH"}

    full_path = VICTIM_APP_PATH / relative_path
    if not full_path.exists():
        return {"diff": "", "applied": False, "policy_blocked": f"FILE_NOT_FOUND: {relative_path}"}

    try:
        with open(full_path, "r", encoding="utf-8") as f:
            old_content = f.read()

        # Create temp file for diff
        import tempfile
        with tempfile.NamedTemporaryFile(mode="w", suffix=".py", delete=False, encoding="utf-8") as f:
            f.write(old_content)
            old_file = f.name
        with tempfile.NamedTemporaryFile(mode="w", suffix=".py", delete=False, encoding="utf-8") as f:
            f.write(new_content)
            new_file = f.name

        # Get git diff
        diff_res = subprocess.run(
            ["git", "diff", "--no-index", old_file, new_file],
            cwd=str(VICTIM_APP_PATH),
            capture_output=True,
            text=True,
            timeout=5
        )

        # Clean up temp files
        os.unlink(old_file)
        os.unlink(new_file)

        diff_text = diff_res.stdout if diff_res.returncode in (0, 1) else diff_res.stderr

        # Policy: check diff lines limit
        ok, diff_lines = check_diff_lines_limit(diff_text)
        if not ok:
            log_incident_event(incident_id, "PATCH_BLOCKED", {"reason": "diff_too_large", "lines": diff_lines, "file": relative_path})
            return {"diff": diff_text, "applied": False, "policy_blocked": f"DIFF_TOO_LARGE: {diff_lines} > 25 lines"}

        # Apply the patch
        with open(full_path, "w", encoding="utf-8") as f:
            f.write(new_content)

        # Get final git diff
        final_diff = subprocess.run(
            ["git", "diff", relative_path],
            cwd=str(VICTIM_APP_PATH),
            capture_output=True,
            text=True,
            timeout=5
        ).stdout

        log_incident_event(incident_id, "PATCH_APPLIED", {"file": relative_path, "is_test_file": is_test_file, "diff_lines": diff_lines})

        return {
            "diff": final_diff,
            "applied": True,
            "policy_blocked": None
        }
    except Exception as e:
        return {"diff": "", "applied": False, "policy_blocked": f"ERROR: {str(e)}"}


@mcp.tool()
def run_test_suite(incident_id: str) -> dict:
    """Run pytest on victim_app and return results."""
    log_incident_event(incident_id, "TESTS_STARTED", {})
    try:
        result = subprocess.run(
            [sys.executable, "-m", "pytest", "-v", "tests/"],
            cwd=str(VICTIM_APP_PATH),
            capture_output=True,
            text=True,
            timeout=60
        )

        # Parse test counts from output
        stdout = result.stdout
        tests_run = stdout.count("PASSED") + stdout.count("FAILED") + stdout.count("ERROR")

        # More accurate parsing
        import re
        passed = len(re.findall(r"PASSED|passed", stdout))
        failed = len(re.findall(r"FAILED|failed", stdout))
        errors = len(re.findall(r"ERROR|error", stdout.lower()))

        res = {
            "exit_code": result.returncode,
            "stdout": stdout,
            "stderr": result.stderr,
            "tests_run": tests_run,
            "tests_passed": passed,
            "tests_failed": failed
        }
        log_incident_event(incident_id, "TESTS_COMPLETED", res)
        return res
    except Exception as e:
        res = {"exit_code": -1, "stdout": "", "stderr": str(e), "tests_run": 0, "tests_passed": 0, "tests_failed": 0}
        log_incident_event(incident_id, "TESTS_FAILED", {"error": str(e)})
        return res


@mcp.tool()
def commit_reload_and_verify(incident_id: str, commit_message: str) -> dict:
    """Commit changes, restart victim_app, replay failing request, check metrics. Auto-revert on failure."""
    log_incident_event(incident_id, "COMMIT_VERIFY_STARTED", {"commit_message": commit_message})

    try:
        # 1. Git add all
        subprocess.run(
            ["git", "add", "-A"],
            cwd=str(VICTIM_APP_PATH),
            capture_output=True,
            text=True,
            timeout=10
        )

        # 2. Git commit
        commit_res = subprocess.run(
            ["git", "commit", "-m", commit_message],
            cwd=str(VICTIM_APP_PATH),
            capture_output=True,
            text=True,
            timeout=10
        )

        if commit_res.returncode != 0:
            log_incident_event(incident_id, "COMMIT_FAILED", {"stderr": commit_res.stderr})
            return {
                "committed": False,
                "reverted": False,
                "replay_status": 0,
                "replay_body": {},
                "metrics_after": {},
                "verification_proof": f"Commit failed: {commit_res.stderr}"
            }

        # 3. Restart victim_app (via supervisor)
        # The tracker will handle restart via supervisor, but we can also do a quick health check
        import requests
        try:
            # Try to hit victim_app health - it should be managed by tracker supervisor
            health = requests.get("http://localhost:8001/health", timeout=5)
            app_healthy = health.status_code == 200
        except Exception:
            app_healthy = False

        # 4. Replay the failing request (get from incident)
        if not TRACKER_DB_PATH.exists():
            return {
                "committed": True,
                "reverted": False,
                "replay_status": 0,
                "replay_body": {},
                "metrics_after": {},
                "verification_proof": "Tracker DB not found for replay"
            }

        conn = sqlite3.connect(TRACKER_DB_PATH)
        conn.row_factory = sqlite3.Row
        cursor = conn.cursor()
        cursor.execute("SELECT * FROM incidents WHERE id = ?", (incident_id,))
        inc_row = cursor.fetchone()
        conn.close()

        if not inc_row:
            return {
                "committed": True,
                "reverted": False,
                "replay_status": 0,
                "replay_body": {},
                "metrics_after": {},
                "verification_proof": "Incident not found for replay"
            }

        incident = dict(inc_row)
        payload = json.loads(incident["payload_json"])
        method = incident["method"]
        endpoint = incident["endpoint"]

        # 5. Replay request
        try:
            if method.upper() == "POST":
                replay_res = requests.post(f"http://localhost:8001{endpoint}", json=payload, timeout=10)
            else:
                replay_res = requests.get(f"http://localhost:8001{endpoint}", timeout=10)

            replay_status = replay_res.status_code
            replay_body = replay_res.json() if "json" in replay_res.headers.get("content-type", "") else replay_res.text
            replay_success = replay_status < 400
        except Exception as e:
            replay_status = 0
            replay_body = str(e)
            replay_success = False

        # 6. Get metrics after
        try:
            metrics_res = requests.get("http://localhost:8001/metrics", timeout=5)
            metrics_after = metrics_res.json() if metrics_res.status_code == 200 else {}
        except Exception:
            metrics_after = {}

        # 7. Check if we need to auto-revert
        policy = load_policy()
        auto_revert = policy.get("auto_revert_on_failed_verify", True)

        reverted = False
        if auto_revert and not replay_success:
            # Revert the commit
            subprocess.run(
                ["git", "revert", "--no-edit", "HEAD"],
                cwd=str(VICTIM_APP_PATH),
                capture_output=True,
                text=True,
                timeout=10
            )
            # Restart would be handled by tracker supervisor
            reverted = True
            log_incident_event(incident_id, "AUTO_REVERTED", {"replay_status": replay_status})

        verification_proof = f"Replay: {replay_status} {'SUCCESS' if replay_success else 'FAILED'}. "
        verification_proof += f"Error rate: {metrics_after.get('error_rate_percent', 'N/A')}%. "
        if reverted:
            verification_proof += "AUTO-REVERTED due to failed verification."

        log_incident_event(incident_id, "COMMIT_VERIFY_COMPLETED", {
            "replay_status": replay_status,
            "replay_success": replay_success,
            "reverted": reverted
        })

        return {
            "committed": True,
            "reverted": reverted,
            "replay_status": replay_status,
            "replay_body": replay_body,
            "metrics_after": metrics_after,
            "verification_proof": verification_proof
        }
    except Exception as e:
        log_incident_event(incident_id, "COMMIT_VERIFY_ERROR", {"error": str(e)})
        return {
            "committed": False,
            "reverted": False,
            "replay_status": 0,
            "replay_body": {},
            "metrics_after": {},
            "verification_proof": f"Error: {str(e)}"
        }


@mcp.tool()
def update_incident(incident_id: str, status: str = None, playbook: str = None,
                    root_cause: str = None, proposed_fix: str = None,
                    verification_proof: str = None) -> dict:
    """Update incident fields: status, playbook, root_cause, proposed_fix, verification_proof."""
    if not TRACKER_DB_PATH.exists():
        return {"updated": False, "incident": None, "error": "Tracker DB not found"}

    try:
        conn = sqlite3.connect(TRACKER_DB_PATH)
        updates = []
        params = []
        if status is not None:
            updates.append("status = ?")
            params.append(status)
        if playbook is not None:
            updates.append("playbook = ?")
            params.append(playbook)
        if root_cause is not None:
            updates.append("root_cause = ?")
            params.append(root_cause)
        if proposed_fix is not None:
            updates.append("proposed_fix = ?")
            params.append(proposed_fix)
        if verification_proof is not None:
            updates.append("verification_proof = ?")
            params.append(verification_proof)

        if not updates:
            return {"updated": False, "incident": None, "error": "No fields to update"}

        updates.append("updated_at = ?")
        from datetime import datetime
        params.append(datetime.utcnow().isoformat())
        params.append(incident_id)

        conn.execute(f"UPDATE incidents SET {', '.join(updates)} WHERE id = ?", params)
        conn.commit()

        # Fetch updated incident
        conn.row_factory = sqlite3.Row
        cursor = conn.cursor()
        cursor.execute("SELECT * FROM incidents WHERE id = ?", (incident_id,))
        inc = cursor.fetchone()
        conn.close()

        log_incident_event(incident_id, "INCIDENT_UPDATED", {
            "status": status, "playbook": playbook,
            "root_cause": root_cause, "proposed_fix": proposed_fix
        })

        return {
            "updated": True,
            "incident": dict(inc) if inc else None
        }
    except Exception as e:
        return {"updated": False, "incident": None, "error": str(e)}


if __name__ == "__main__":
    mcp.run()