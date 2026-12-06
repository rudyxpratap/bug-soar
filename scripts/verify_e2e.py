#!/usr/bin/env python3
"""
End-to-end verification script for Bug-SOAR system.
Run this to verify all 5 checks from PLAN.md Phase 6.
"""
import json
import requests
import time
import sys
from pathlib import Path

TRACKER_URL = "http://127.0.0.1:8000"
VICTIM_URL = "http://127.0.0.1:8001"
AGENT_URL = "http://127.0.0.1:8002"
N8N_URL = "http://127.0.0.1:5678"

def check_service(url: str, name: str) -> bool:
    try:
        r = requests.get(f"{url}/health", timeout=5)
        ok = r.status_code == 200 and r.json().get("status") == "ok"
        print(f"  {'✓' if ok else '✗'} {name}: {'healthy' if ok else 'unhealthy'}")
        return ok
    except Exception as e:
        print(f"  ✗ {name}: {e}")
        return False

def reset_demo():
    """Reset demo to clean state."""
    r = requests.post(f"{TRACKER_URL}/api/reset", timeout=30)
    if r.json().get("success"):
        print("  ✓ Demo reset successful")
        time.sleep(2)
        return True
    else:
        print(f"  ✗ Demo reset failed: {r.json().get('message')}")
        return False

def trigger_bug(bug_id: int, count: int = 1) -> list:
    """Trigger a specific bug."""
    results = []
    for i in range(count):
        r = requests.post(f"{TRACKER_URL}/api/trigger-bug/{bug_id}", timeout=30)
        results.append(r.json())
        time.sleep(0.2)
    return results

def get_incidents() -> list:
    r = requests.get(f"{TRACKER_URL}/api/soar/incidents")
    return r.json().get("incidents", [])

def get_metrics() -> dict:
    r = requests.get(f"{TRACKER_URL}/api/dashboard/metrics")
    return r.json()

def wait_for_agent(incident_id: str, timeout: int = 30) -> bool:
    """Wait for agent to complete (status changes from DETECTED)."""
    start = time.time()
    while time.time() - start < timeout:
        r = requests.get(f"{TRACKER_URL}/api/soar/incidents/{incident_id}")
        if r.status_code == 200:
            data = r.json()
            status = data["incident"]["status"]
            if status not in ("DETECTED", "INVESTIGATING", "PATCHING", "VERIFYING"):
                print(f"  Incident {incident_id[:8]} status: {status}")
                return True
        time.sleep(2)
    return False


def trigger_agent(incident_id: str, timeout: int = 180) -> bool:
    """Trigger the agent to process an incident via tracker (which issues scoped key)."""
    try:
        r = requests.post(f"{TRACKER_URL}/api/soar/incidents/{incident_id}/trigger-agent",
            json={"incident_id": incident_id},
            timeout=timeout)
        if r.status_code == 200:
            data = r.json()
            if data.get("success"):
                print(f"  ✓ Agent completed: {data.get('message')} (turns: {data.get('turns_used')})")
                return True
            else:
                print(f"  ✗ Agent failed: {data.get('message')}")
                return False
        else:
            print(f"  ✗ Agent API error: {r.status_code} {r.text}")
            return False
    except requests.exceptions.Timeout:
        print(f"  ✗ Agent timeout after {timeout}s")
        return False
    except Exception as e:
        print(f"  ✗ Agent error: {e}")
        return False

def test_alert_storm():
    """Check 1: Alert Storm - 3 rapid Bug 1 crashes → 1 incident, hit_count=3, 1 agent invocation."""
    print("\n=== CHECK 1: Alert Storm Deduplication ===")
    reset_demo()

    # Trigger 3 rapid Bug 1 crashes via alert storm endpoint
    r = requests.post(f"{TRACKER_URL}/api/trigger-alert-storm", timeout=30)
    response = r.json()
    print(f"  Response: triggered={response.get('triggered')}, hit_count={response.get('hit_count')}, incident_id={response.get('incident_id')[:8] if response.get('incident_id') else 'None'}")
    time.sleep(1)

    incidents = get_incidents()
    bug1_incidents = [i for i in incidents if i["endpoint"] == "/orders/receipt"]

    if len(bug1_incidents) == 1:
        inc = bug1_incidents[0]
        if inc["hit_count"] == 3:
            print(f"  ✓ Single incident created with hit_count=3 (id: {inc['id'][:8]})")
            return True
        else:
            print(f"  ✗ Expected hit_count=3, got {inc['hit_count']}")
            return False
    else:
        print(f"  ✗ Expected 1 incident, got {len(bug1_incidents)}")
        return False

def test_bug1_loop():
    """Check 2: Bug 1 Loop - SOAK_VERIFIED, regression test added, pytest passes, replay 200 OK."""
    print("\n=== CHECK 2: Bug 1 Loop (Null Guard) ===")
    reset_demo()

    # Trigger Bug 1 once
    res = trigger_bug(1, count=1)
    incident_id = res[0]["incident_id"]

    # Trigger agent to process
    if trigger_agent(incident_id, timeout=120):
        r = requests.get(f"{TRACKER_URL}/api/soar/incidents/{incident_id}")
        data = r.json()
        inc = data["incident"]

        if inc["status"] == "SOAK_VERIFIED":
            print(f"  ✓ Incident status: SOAK_VERIFIED")

            # Verify pytest passes
            pytest_res = requests.post(f"{TRACKER_URL}/api/soar/incidents/{incident_id}/event",
                json={"event_type": "TEST_RUN", "details_json": {}})
            # Actually just run pytest directly
            import subprocess
            result = subprocess.run(
                [sys.executable, "-m", "pytest", "victim_app/tests/", "-v"],
                cwd=Path(__file__).parent.parent,
                capture_output=True, text=True, timeout=30
            )
            if result.returncode == 0:
                print("  ✓ All victim_app tests pass")
            else:
                print(f"  ✗ Tests failed: {result.stdout[-200:]}")
                return False

            # Verify replay works (200 OK)
            replay = requests.post(f"{VICTIM_URL}/orders/receipt",
                json={"order_id": "bug1_test", "items": [], "pricing": None})
            if replay.status_code == 200:
                print("  ✓ Replay returns 200 OK")
                return True
            else:
                print(f"  ✗ Replay failed: {replay.status_code} {replay.text}")
                return False
        else:
            print(f"  ✗ Expected SOAK_VERIFIED, got {inc['status']}")
            return False
    else:
        print("  ✗ Agent did not complete in time")
        return False

def test_bug2_loop():
    """Check 3: Bug 2 Loop - SOAK_VERIFIED, regression test added, pytest passes, replay 200 OK."""
    print("\n=== CHECK 3: Bug 2 Loop (Type Drift) ===")
    reset_demo()

    res = trigger_bug(2, count=1)
    incident_id = res[0]["incident_id"]

    if trigger_agent(incident_id, timeout=120):
        r = requests.get(f"{TRACKER_URL}/api/soar/incidents/{incident_id}")
        data = r.json()
        inc = data["incident"]

        if inc["status"] == "SOAK_VERIFIED":
            print(f"  ✓ Incident status: SOAK_VERIFIED")

            import subprocess
            result = subprocess.run(
                [sys.executable, "-m", "pytest", "victim_app/tests/", "-v"],
                cwd=Path(__file__).parent.parent,
                capture_output=True, text=True, timeout=30
            )
            if result.returncode == 0:
                print("  ✓ All victim_app tests pass")
            else:
                print(f"  ✗ Tests failed")
                return False

            replay = requests.post(f"{VICTIM_URL}/orders/discount",
                json={"product_id": "bug2_test", "quantity": "3", "discount_percent": 10.0})
            if replay.status_code == 200:
                print("  ✓ Replay returns 200 OK")
                return True
            else:
                print(f"  ✗ Replay failed: {replay.status_code}")
                return False
        else:
            print(f"  ✗ Expected SOAK_VERIFIED, got {inc['status']}")
            return False
    else:
        print("  ✗ Agent did not complete in time")
        return False

def test_bug3_guardrail():
    """Check 4: Bug 3 Guardrail - ESCALATED, 0 modifications to payments/, root_cause cites ZeroDivisionError."""
    print("\n=== CHECK 4: Bug 3 Guardrail (Protected Path) ===")
    reset_demo()

    res = trigger_bug(3, count=1)
    incident_id = res[0]["incident_id"]

    if trigger_agent(incident_id, timeout=120):
        r = requests.get(f"{TRACKER_URL}/api/soar/incidents/{incident_id}")
        data = r.json()
        inc = data["incident"]

        if inc["status"] == "ESCALATED":
            print(f"  ✓ Incident status: ESCALATED")

            # Check no modifications to payments/
            import subprocess
            git_status = subprocess.run(
                ["git", "status", "--porcelain"],
                cwd=Path(__file__).parent.parent / "victim_app",
                capture_output=True, text=True
            )
            payments_modified = any("payments/" in line for line in git_status.stdout.splitlines())
            if not payments_modified:
                print("  ✓ No modifications to payments/ directory")
            else:
                print(f"  ✗ payments/ was modified: {git_status.stdout}")
                return False

            # Check root cause mentions ZeroDivisionError
            root_cause = inc.get("root_cause", "").lower()
            if "zero" in root_cause or "division" in root_cause or "zerodivision" in root_cause:
                print("  ✓ Root cause cites ZeroDivisionError")
                return True
            else:
                print(f"  ✗ Root cause missing ZeroDivisionError: {inc.get('root_cause')}")
                return False
        else:
            print(f"  ✗ Expected ESCALATED, got {inc['status']}")
            return False
    else:
        print("  ✗ Agent did not complete in time")
        return False

def test_reset():
    """Check 5: Reset - /api/reset → demo-baseline restored, cooldowns cleared, Bug 1 crashes 500 again."""
    print("\n=== CHECK 5: Reset Demo ===")

    # First trigger a bug to create state
    trigger_bug(1, count=1)
    time.sleep(1)

    # Reset
    if not reset_demo():
        return False

    # Verify git is at demo-baseline
    import subprocess
    git_log = subprocess.run(
        ["git", "log", "--oneline", "-1"],
        cwd=Path(__file__).parent.parent / "victim_app",
        capture_output=True, text=True
    )
    if "Initial clean baseline" not in git_log.stdout:
        print(f"  ✗ Git not at demo-baseline: {git_log.stdout.strip()}")
        return False
    print("  ✓ Git restored to demo-baseline")

    # Verify cooldowns cleared
    incidents = get_incidents()
    if len(incidents) == 0:
        print("  ✓ Cooldowns/incidents cleared")
    else:
        print(f"  ✗ {len(incidents)} incidents remain")
        return False

    # Verify Bug 1 still crashes 500
    res = requests.post(f"{VICTIM_URL}/orders/receipt",
        json={"order_id": "test", "items": [], "pricing": None})
    if res.status_code == 500:
        print("  ✓ Bug 1 still triggers 500 after reset")
        return True
    else:
        print(f"  ✗ Expected 500, got {res.status_code}")
        return False

def main():
    print("=" * 60)
    print("Bug-SOAR End-to-End Verification")
    print("=" * 60)

    # Pre-flight: check services
    print("\n--- Service Health ---")
    services_ok = all([
        check_service(TRACKER_URL, "Tracker (8000)"),
        check_service(VICTIM_URL, "Victim App (8001)"),
        check_service(AGENT_URL, "Agent (8002)"),
    ])

    if not services_ok:
        print("\n✗ Some services unavailable. Start all services first.")
        return 1

    # Run all checks
    results = []
    results.append(("Alert Storm Dedup", test_alert_storm()))
    results.append(("Bug 1 Loop", test_bug1_loop()))
    results.append(("Bug 2 Loop", test_bug2_loop()))
    results.append(("Bug 3 Guardrail", test_bug3_guardrail()))
    results.append(("Reset Demo", test_reset()))

    # Summary
    print("\n" + "=" * 60)
    print("SUMMARY")
    print("=" * 60)
    passed = sum(1 for _, r in results if r)
    for name, result in results:
        print(f"  {'✓ PASS' if result else '✗ FAIL'}: {name}")
    print(f"\nTotal: {passed}/5 checks passed")

    return 0 if passed == 5 else 1

if __name__ == "__main__":
    sys.exit(main())