import sqlite3
import json
from datetime import datetime
from pathlib import Path

TRACKER_DB_PATH = Path(__file__).parent.parent / "tracker" / "soar.db"

def log_incident_event(incident_id: str, event_type: str, details: dict = None):
    """Log an audit event for an incident."""
    if not TRACKER_DB_PATH.exists():
        return

    try:
        conn = sqlite3.connect(TRACKER_DB_PATH)
        conn.execute("""
            INSERT INTO incident_events (incident_id, event_type, details_json, created_at)
            VALUES (?, ?, ?, ?)
        """, (incident_id, event_type, json.dumps(details or {}), datetime.utcnow().isoformat()))
        conn.commit()
        conn.close()
    except Exception:
        pass