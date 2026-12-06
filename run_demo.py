#!/usr/bin/env python3
"""
Single-command launcher for Bug-SOAR demo.
Starts all 4 services in background: key_gateway (8003), tracker (8000), victim_app (8001), agent (8002).
"""
import subprocess
import sys
import os
import time
import signal
import threading
from pathlib import Path

# Load .env at the very top before any other imports
from dotenv import load_dotenv
dotenv_path = Path(__file__).resolve().parent / ".env"
load_dotenv(dotenv_path=dotenv_path, override=True)

PROJECT_ROOT = Path(__file__).parent

processes = []

def start_service(name: str, cmd: list, cwd: Path = None, env: dict = None):
    """Start a service and track its process."""
    full_env = os.environ.copy()
    if env:
        full_env.update(env)

    print(f"[*] Starting {name}...")
    proc = subprocess.Popen(
        cmd,
        cwd=str(cwd or PROJECT_ROOT),
        env=full_env,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )
    processes.append((name, proc))
    return proc


def wait_for_health(url: str, name: str, timeout: int = 15) -> bool:
    """Wait for a service to become healthy."""
    import requests
    start = time.time()
    while time.time() - start < timeout:
        try:
            r = requests.get(f"{url}/health", timeout=5)
            if r.status_code == 200:
                print(f"[✓] {name} is healthy (HTTP 200)")
                return True
            else:
                print(f"[{name}] Health check returned {r.status_code}: {r.text[:100]}")
        except Exception as e:
            pass
        time.sleep(1)
    print(f"[✗] {name} failed to become healthy after {timeout}s")
    return False


def main():
    print("=" * 60)
    print("Bug-SOAR Demo Launcher (4 Services)")
    print("=" * 60)

    # Check for required env vars
    if not os.getenv("NVIDIA_API_KEY") and not os.getenv("NIM_API_KEY") and not os.getenv("LLM_API_KEY"):
        print("\n[!] WARNING: NVIDIA_API_KEY / NIM_API_KEY / LLM_API_KEY not set")
        print("    key_gateway will fail to start.")
        print()

    # Start services
    print("\n--- Starting Services ---\n")

    # 1. key_gateway (port 8003) - MUST start first for broker
    key_gateway_proc = start_service(
        "key_gateway",
        [sys.executable, "-m", "uvicorn", "key_gateway.main:app", "--host", "127.0.0.1", "--port", "8003"],
        cwd=PROJECT_ROOT
    )

    if not wait_for_health("http://127.0.0.1:8003", "key_gateway", timeout=20):
        print("key_gateway failed to start. Check logs.")
        return 1

    # 2. Tracker (port 8000) - includes victim_app supervisor
    tracker_proc = start_service(
        "Tracker",
        [sys.executable, "-m", "uvicorn", "tracker.main:app", "--host", "127.0.0.1", "--port", "8000"],
        cwd=PROJECT_ROOT
    )

    if not wait_for_health("http://127.0.0.1:8000", "Tracker", timeout=20):
        print("Tracker failed to start. Check logs.")
        return 1

    # 3. Agent (port 8002)
    agent_proc = start_service(
        "Agent",
        [sys.executable, "-m", "uvicorn", "agent.main:app", "--host", "127.0.0.1", "--port", "8002"],
        cwd=PROJECT_ROOT
    )

    if not wait_for_health("http://127.0.0.1:8002", "Agent", timeout=20):
        print("Agent failed to start.")
        return 1

    print("\n" + "=" * 60)
    print("All 4 Services Running!")
    print("=" * 60)
    print("key_gateway:   http://127.0.0.1:8003  (broker + gateway)")
    print("Tracker:       http://127.0.0.1:8000  (SOAR API + victim_app supervisor)")
    print("Victim App:    http://127.0.0.1:8001  (managed by tracker)")
    print("Agent:         http://127.0.0.1:8002  (SOAR agent via key_gateway)")
    print()
    print("Try these:")
    print("  curl -X POST http://127.0.0.1:8000/api/trigger-bug/1")
    print("  curl -X POST http://127.0.0.1:8000/api/trigger-alert-storm")
    print("  curl -X POST http://127.0.0.1:8000/api/reset")
    print()
    print("Run E2E verification:")
    print("  python scripts/verify_e2e.py")
    print()
    print("Press Ctrl+C to stop all services")
    print("=" * 60)

    try:
        # Keep running
        while True:
            time.sleep(1)
            # Check if any process died
            for name, proc in processes:
                if proc.poll() is not None:
                    print(f"[!] {name} exited with code {proc.returncode}")
    except KeyboardInterrupt:
        print("\n\n[*] Shutting down...")
        for name, proc in processes:
            print(f"[*] Stopping {name}...")
            proc.terminate()
            try:
                proc.wait(timeout=5)
            except subprocess.TimeoutExpired:
                proc.kill()
        print("[*] Done")


if __name__ == "__main__":
    main()