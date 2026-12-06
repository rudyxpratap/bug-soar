import pytest
import requests
import time

TRACKER_URL = "http://localhost:8000"

def test_cooldown_flow():
    # 1. Create an incident
    res = requests.post(f"{TRACKER_URL}/api/soar/incidents", json={
        "fingerprint": "test_fp_cooldown_1",
        "service": "victim_app",
        "endpoint": "/orders/receipt",
        "method": "POST",
        "payload_json": {"order_id": "c1"},
        "stack_trace": "TypeError: receipt.py:18",
        "cooldown_seconds": 5
    })
    assert res.status_code == 200
    data = res.json()
    incident_id = data["incident_id"]

    # 2. Check cooldown immediately -> should be in cooldown
    c_res = requests.get(f"{TRACKER_URL}/api/soar/cooldown/test_fp_cooldown_1")
    assert c_res.status_code == 200
    c_data = c_res.json()
    assert c_data["in_cooldown"] is True
    assert c_data["incident_id"] == incident_id
    assert c_data["active"] is True

    # 3. Increment hit count
    h_res = requests.post(f"{TRACKER_URL}/api/soar/incidents/{incident_id}/hit")
    assert h_res.status_code == 200
    assert h_res.json()["hit_count"] == 2

    # 4. Wait 6 seconds for cooldown to expire
    time.sleep(6)
    c_res_expired = requests.get(f"{TRACKER_URL}/api/soar/cooldown/test_fp_cooldown_1")
    assert c_res_expired.json()["in_cooldown"] is False

def test_past_incidents_search():
    res = requests.get(f"{TRACKER_URL}/api/soar/past-incidents/search?q=receipt")
    assert res.status_code == 200
    matches = res.json()["matches"]
    assert len(matches) >= 2

def test_dashboard_metrics():
    res = requests.get(f"{TRACKER_URL}/api/dashboard/metrics")
    assert res.status_code == 200
    metrics = res.json()
    assert metrics["victim_app_health"] == "healthy"
    assert isinstance(metrics["recent_incidents"], list)
