import pytest
from pathlib import Path
from mcp_server.server import (
    get_error_context, search_past_incidents, read_source_file,
    apply_safe_patch, run_test_suite, commit_reload_and_verify, update_incident
)
from mcp_server.policy import is_path_protected, check_diff_lines_limit, load_policy

def test_guardrails_policy():
    # Protected paths
    assert is_path_protected("payments/charge.py") is True
    assert is_path_protected("payments/other.py") is True
    assert is_path_protected("auth/login.py") is True
    assert is_path_protected("config/settings.py") is True
    assert is_path_protected("soar_policy.yaml") is True

    # Non-protected
    assert is_path_protected("orders/receipt.py") is False
    assert is_path_protected("orders/discount.py") is False

    # Path traversal blocked
    assert is_path_protected("../config/secret.py") is True
    assert is_path_protected("/etc/passwd") is True

    # Exception types
    assert load_policy()["allowed_playbooks"] == ["NULL_GUARD", "TYPE_DRIFT"]

def test_diff_lines_limit():
    # Small diff - should pass
    small_diff = """- old line
+ new line"""
    ok, lines = check_diff_lines_limit(small_diff)
    assert ok is True
    assert lines == 2

    # Large diff - should fail (26 lines)
    large_diff = "\n".join([f"+ line {i}" for i in range(26)])
    ok, lines = check_diff_lines_limit(large_diff)
    assert ok is False
    assert lines == 26

def test_mcp_get_error_context():
    # Need an incident in DB first
    import sqlite3
    from pathlib import Path
    DB_PATH = Path("tracker/soar.db")
    if not DB_PATH.exists():
        pytest.skip("Tracker DB not found")

    conn = sqlite3.connect(DB_PATH)
    cursor = conn.cursor()
    cursor.execute("SELECT id FROM incidents LIMIT 1")
    row = cursor.fetchone()
    conn.close()

    if not row:
        pytest.skip("No incidents in DB")

    res = get_error_context(row[0])
    assert "stack_trace" in res
    assert "failing_payload" in res
    assert "hit_count" in res
    assert "recent_git_log" in res

def test_mcp_search_past_incidents():
    res = search_past_incidents("receipt")
    assert "matches" in res
    assert "anti_anchoring_reminder" in res
    assert len(res["matches"]) >= 2

def test_mcp_read_source_file():
    res = read_source_file("orders/receipt.py", 1, 20)
    assert "content" in res
    assert "lines" in res
    assert res["lines"] > 0

    # Path traversal blocked
    res = read_source_file("../tracker/db.py")
    assert res["error"] == "Path traversal blocked"

def test_mcp_run_pytest():
    res = run_test_suite("test-incident")
    assert "exit_code" in res
    assert res["exit_code"] == 0

def test_mcp_apply_safe_patch_protected_path():
    """Patching payments/charge.py should be blocked by policy."""
    res = apply_safe_patch("test-incident", "payments/charge.py",
                          "print('hacked')", is_test_file=False)
    assert res["applied"] is False
    assert res["policy_blocked"] == "PROTECTED_PATH"

def test_mcp_apply_safe_patch_path_traversal():
    """Path traversal should be blocked."""
    res = apply_safe_patch("test-incident", "../tracker/db.py",
                          "print('hacked')", is_test_file=False)
    assert res["applied"] is False
    assert res["policy_blocked"] == "PATH_TRAVERSAL"

def test_mcp_update_incident():
    # First create an incident
    import sqlite3
    DB_PATH = Path("tracker/soar.db")
    if not DB_PATH.exists():
        pytest.skip("Tracker DB not found")

    conn = sqlite3.connect(DB_PATH)
    cursor = conn.cursor()
    cursor.execute("SELECT id FROM incidents LIMIT 1")
    row = cursor.fetchone()
    conn.close()

    if not row:
        pytest.skip("No incidents in DB")

    res = update_incident(row[0], status="INVESTIGATING", playbook="NULL_GUARD")
    assert res["updated"] is True
    assert res["incident"]["status"] == "INVESTIGATING"
    assert res["incident"]["playbook"] == "NULL_GUARD"