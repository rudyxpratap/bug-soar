import subprocess
import time
import requests
import threading
import sys
from pathlib import Path
from typing import Optional
import signal
import os


class VictimAppSupervisor:
    """Manages the victim_app process lifecycle."""

    def __init__(self, victim_app_path: str = None):
        if victim_app_path is None:
            # Default to sibling victim_app directory
            self.victim_app_path = Path(__file__).parent.parent / "victim_app"
        else:
            self.victim_app_path = Path(victim_app_path)

        self.process: Optional[subprocess.Popen] = None
        self.port = 8001
        self.base_url = f"http://127.0.0.1:{self.port}"
        self._lock = threading.Lock()

    def start(self, timeout: int = 10) -> bool:
        """Start the victim_app process."""
        with self._lock:
            if self.is_running():
                return True

            try:
                self.process = subprocess.Popen(
                    [sys.executable, "main.py"],
                    cwd=str(self.victim_app_path),
                    stdout=subprocess.DEVNULL,
                    stderr=subprocess.DEVNULL,
                    start_new_session=True  # Allows killing the process group
                )

                # Wait for health check
                for _ in range(timeout * 2):
                    if self.is_running():
                        return True
                    time.sleep(0.5)

                # If we get here, startup failed
                self.stop()
                return False
            except Exception as e:
                print(f"Failed to start victim_app: {e}")
                return False

    def stop(self) -> bool:
        """Stop the victim_app process."""
        with self._lock:
            if self.process is None:
                return True

            try:
                # Kill the process group
                if os.name == 'nt':  # Windows
                    self.process.terminate()
                else:
                    os.killpg(os.getpgid(self.process.pid), signal.SIGTERM)

                self.process.wait(timeout=5)
                self.process = None
                return True
            except Exception as e:
                print(f"Failed to stop victim_app: {e}")
                try:
                    self.process.kill()
                    self.process.wait(timeout=2)
                except Exception:
                    pass
                self.process = None
                return False

    def restart(self, timeout: int = 10) -> bool:
        """Restart the victim_app process."""
        self.stop()
        time.sleep(1)
        return self.start(timeout)

    def is_running(self) -> bool:
        """Check if victim_app is running and healthy."""
        try:
            resp = requests.get(f"{self.base_url}/health", timeout=2)
            return resp.status_code == 200 and resp.json().get("status") == "ok"
        except Exception:
            return False

    def get_metrics(self) -> Optional[dict]:
        """Get victim_app metrics."""
        try:
            resp = requests.get(f"{self.base_url}/metrics", timeout=5)
            if resp.status_code == 200:
                return resp.json()
        except Exception:
            pass
        return None

    def replay_request(self, method: str, endpoint: str, payload: dict) -> dict:
        """Replay a failing request to verify fix."""
        url = f"{self.base_url}{endpoint}"
        try:
            if method.upper() == "POST":
                resp = requests.post(url, json=payload, timeout=10)
            elif method.upper() == "GET":
                resp = requests.get(url, timeout=10)
            else:
                resp = requests.request(method, url, json=payload, timeout=10)

            return {
                "status_code": resp.status_code,
                "body": resp.json() if resp.headers.get("content-type", "").startswith("application/json") else resp.text,
                "success": resp.status_code < 400
            }
        except Exception as e:
            return {
                "status_code": 0,
                "body": str(e),
                "success": False
            }


# Global supervisor instance
_supervisor: Optional[VictimAppSupervisor] = None


def get_supervisor() -> VictimAppSupervisor:
    global _supervisor
    if _supervisor is None:
        _supervisor = VictimAppSupervisor()
    return _supervisor


def init_supervisor(victim_app_path: str = None):
    global _supervisor
    _supervisor = VictimAppSupervisor(victim_app_path)
    return _supervisor