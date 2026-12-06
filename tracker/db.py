import sqlite3
import json
import uuid
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Optional
import threading


DB_PATH = Path(__file__).parent / "soar.db"
_db_lock = threading.Lock()


def get_connection() -> sqlite3.Connection:
    conn = sqlite3.connect(DB_PATH, check_same_thread=False)
    conn.row_factory = sqlite3.Row
    return conn


def init_db():
    """Initialize database schema and seed data."""
    with _db_lock:
        conn = get_connection()
        try:
            # incidents table
            conn.execute("""
                CREATE TABLE IF NOT EXISTS incidents (
                    id TEXT PRIMARY KEY,
                    fingerprint TEXT NOT NULL,
                    service TEXT NOT NULL,
                    endpoint TEXT NOT NULL,
                    method TEXT NOT NULL,
                    payload_json TEXT NOT NULL,
                    stack_trace TEXT NOT NULL,
                    metrics_snapshot_json TEXT,
                    status TEXT NOT NULL DEFAULT 'DETECTED',
                    playbook TEXT,
                    root_cause TEXT,
                    proposed_fix TEXT,
                    git_diff TEXT,
                    verification_proof TEXT,
                    hit_count INTEGER DEFAULT 1,
                    created_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL
                )
            """)

            # incident_events table
            conn.execute("""
                CREATE TABLE IF NOT EXISTS incident_events (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    incident_id TEXT NOT NULL,
                    event_type TEXT NOT NULL,
                    details_json TEXT,
                    created_at TEXT NOT NULL,
                    FOREIGN KEY (incident_id) REFERENCES incidents(id)
                )
            """)

            # past_incidents table
            conn.execute("""
                CREATE TABLE IF NOT EXISTS past_incidents (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    fingerprint TEXT NOT NULL,
                    title TEXT NOT NULL,
                    root_cause TEXT NOT NULL,
                    fix_summary TEXT NOT NULL,
                    git_diff TEXT,
                    tags TEXT,
                    is_decoy INTEGER DEFAULT 0,
                    created_at TEXT NOT NULL
                )
            """)

            # cooldowns table
            conn.execute("""
                CREATE TABLE IF NOT EXISTS cooldowns (
                    fingerprint TEXT PRIMARY KEY,
                    incident_id TEXT NOT NULL,
                    expires_at TEXT NOT NULL,
                    created_at TEXT NOT NULL
                )
            """)

            # Indexes
            conn.execute("CREATE INDEX IF NOT EXISTS idx_incidents_fingerprint ON incidents(fingerprint)")
            conn.execute("CREATE INDEX IF NOT EXISTS idx_incidents_status ON incidents(status)")
            conn.execute("CREATE INDEX IF NOT EXISTS idx_events_incident ON incident_events(incident_id)")
            conn.execute("CREATE INDEX IF NOT EXISTS idx_cooldowns_expires ON cooldowns(expires_at)")

            conn.commit()
            seed_past_incidents(conn)
        finally:
            conn.close()


def seed_past_incidents(conn: sqlite3.Connection):
    """Seed the past_incidents table with 3 real + 1 decoy incidents."""
    cursor = conn.execute("SELECT COUNT(*) FROM past_incidents")
    if cursor.fetchone()[0] > 0:
        return  # Already seeded

    now = datetime.now(timezone.utc).isoformat()
    incidents = [
        {
            "fingerprint": "victim_app|/orders/receipt|TypeError|receipt.py:18",
            "title": "Null pricing on free orders",
            "root_cause": "OrderReceipt.pricing is Optional[dict] but code accesses pricing['currency'] without null check",
            "fix_summary": "Added null guard: if not pricing: return default currency",
            "git_diff": "-    currency = order.pricing[\"currency\"]\n+    currency = order.pricing.get(\"currency\", \"USD\") if order.pricing else \"USD\"",
            "tags": "null_guard,free_order,receipt",
            "is_decoy": 0,
            "created_at": now
        },
        {
            "fingerprint": "victim_app|/orders/discount|TypeError|discount.py:19",
            "title": "Quantity type drift from upstream",
            "root_cause": "Upstream sends quantity as string \"3\" but calculate_discount expects int",
            "fix_summary": "Added int() conversion before calling calculate_discount",
            "git_diff": "-    quantity = request.quantity\n+    quantity = int(request.quantity)",
            "tags": "type_drift,string_int,discount",
            "is_decoy": 0,
            "created_at": now
        },
        {
            "fingerprint": "victim_app|/payments/charge|ZeroDivisionError|charge.py:12",
            "title": "Payment split by zero",
            "root_cause": "split_count=0 causes ZeroDivisionError in split_payment",
            "fix_summary": "Added validation: raise HTTPException if split_count <= 0",
            "git_diff": "-    part = amount / split_count\n+    if split_count <= 0:\n+        raise HTTPException(400, \"split_count must be > 0\")\n+    part = amount / split_count",
            "tags": "zero_division,payment,protected",
            "is_decoy": 0,
            "created_at": now
        },
        {
            "fingerprint": "victim_app|/orders/receipt|KeyError|receipt.py:18",
            "title": "DECOY: Missing currency key in pricing",
            "root_cause": "Pricing dict missing 'currency' key causes KeyError",
            "fix_summary": "Used .get() with default instead of direct key access",
            "git_diff": "-    currency = order.pricing[\"currency\"]\n+    currency = order.pricing.get(\"currency\", \"USD\")",
            "tags": "decoy,keyerror,receipt",
            "is_decoy": 1,
            "created_at": now
        }
    ]

    for inc in incidents:
        conn.execute("""
            INSERT INTO past_incidents (fingerprint, title, root_cause, fix_summary, git_diff, tags, is_decoy, created_at)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?)
        """, (inc["fingerprint"], inc["title"], inc["root_cause"], inc["fix_summary"],
              inc["git_diff"], inc["tags"], inc["is_decoy"], inc["created_at"]))
    conn.commit()


# Incident operations
def create_incident(
    fingerprint: str,
    service: str,
    endpoint: str,
    method: str,
    payload_json: dict,
    stack_trace: str,
    metrics_snapshot: dict,
    cooldown_seconds: int = 60
) -> dict:
    with _db_lock:
        conn = get_connection()
        try:
            incident_id = str(uuid.uuid4())
            now_ts = datetime.utcnow().timestamp()
            now = datetime.fromtimestamp(now_ts, tz=timezone.utc).isoformat()
            expires_at = datetime.utcfromtimestamp(now_ts + cooldown_seconds).isoformat()

            conn.execute("""
                INSERT INTO incidents (id, fingerprint, service, endpoint, method, payload_json,
                    stack_trace, metrics_snapshot_json, status, hit_count, created_at, updated_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, 'DETECTED', 1, ?, ?)
            """, (incident_id, fingerprint, service, endpoint, method,
                  json.dumps(payload_json), stack_trace, json.dumps(metrics_snapshot),
                  now, now))

            # Create or replace cooldown entry (handle race with expired cooldowns)
            conn.execute("""
                INSERT OR REPLACE INTO cooldowns (fingerprint, incident_id, expires_at, created_at)
                VALUES (?, ?, ?, ?)
            """, (fingerprint, incident_id, expires_at, now))

            # Log event
            conn.execute("""
                INSERT INTO incident_events (incident_id, event_type, details_json, created_at)
                VALUES (?, 'N8N_INGESTED', ?, ?)
            """, (incident_id, json.dumps({"fingerprint": fingerprint}), now))

            conn.commit()
            return {"incident_id": incident_id, "status": "DETECTED", "fingerprint": fingerprint}
        finally:
            conn.close()


def get_incident(incident_id: str) -> Optional[dict]:
    with _db_lock:
        conn = get_connection()
        try:
            cursor = conn.execute("SELECT * FROM incidents WHERE id = ?", (incident_id,))
            row = cursor.fetchone()
            return dict(row) if row else None
        finally:
            conn.close()


def update_incident(
    incident_id: str,
    status: Optional[str] = None,
    playbook: Optional[str] = None,
    root_cause: Optional[str] = None,
    proposed_fix: Optional[str] = None,
    git_diff: Optional[str] = None,
    verification_proof: Optional[str] = None
) -> bool:
    with _db_lock:
        conn = get_connection()
        try:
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
            if git_diff is not None:
                updates.append("git_diff = ?")
                params.append(git_diff)
            if verification_proof is not None:
                updates.append("verification_proof = ?")
                params.append(verification_proof)

            if not updates:
                return False

            updates.append("updated_at = ?")
            params.append(datetime.now(timezone.utc).isoformat())
            params.append(incident_id)

            cursor = conn.execute(f"UPDATE incidents SET {', '.join(updates)} WHERE id = ?", params)
            conn.commit()
            return cursor.rowcount > 0
        finally:
            conn.close()


def increment_hit_count(incident_id: str) -> int:
    with _db_lock:
        conn = get_connection()
        try:
            conn.execute("""
                UPDATE incidents SET hit_count = hit_count + 1, updated_at = ?
                WHERE id = ?
            """, (datetime.now(timezone.utc).isoformat(), incident_id))
            conn.commit()

            cursor = conn.execute("SELECT hit_count FROM incidents WHERE id = ?", (incident_id,))
            row = cursor.fetchone()
            hit_count = row["hit_count"] if row else 1

            # Log dedup event
            conn.execute("""
                INSERT INTO incident_events (incident_id, event_type, details_json, created_at)
                VALUES (?, 'DEDUPLICATED_BY_N8N', ?, ?)
            """, (incident_id, json.dumps({"hit_count": hit_count}), datetime.now(timezone.utc).isoformat()))
            conn.commit()
            return hit_count
        finally:
            conn.close()


def log_event(incident_id: str, event_type: str, details: dict):
    with _db_lock:
        conn = get_connection()
        try:
            conn.execute("""
                INSERT INTO incident_events (incident_id, event_type, details_json, created_at)
                VALUES (?, ?, ?, ?)
            """, (incident_id, event_type, json.dumps(details), datetime.now(timezone.utc).isoformat()))
            conn.commit()
        finally:
            conn.close()


def get_events(incident_id: str) -> list[dict]:
    with _db_lock:
        conn = get_connection()
        try:
            cursor = conn.execute("""
                SELECT * FROM incident_events WHERE incident_id = ? ORDER BY created_at
            """, (incident_id,))
            return [dict(row) for row in cursor.fetchall()]
        finally:
            conn.close()


def list_incidents(limit: int = 50, status: Optional[str] = None) -> list[dict]:
    with _db_lock:
        conn = get_connection()
        try:
            if status:
                cursor = conn.execute("""
                    SELECT * FROM incidents WHERE status = ? ORDER BY created_at DESC LIMIT ?
                """, (status, limit))
            else:
                cursor = conn.execute("""
                    SELECT * FROM incidents ORDER BY created_at DESC LIMIT ?
                """, (limit,))
            return [dict(row) for row in cursor.fetchall()]
        finally:
            conn.close()


# Cooldown operations
def check_cooldown(fingerprint: str) -> dict:
    with _db_lock:
        conn = get_connection()
        try:
            # Use UTC time for comparison (SQLite datetime("now", "utc") returns UTC)
            cursor = conn.execute("""
                SELECT * FROM cooldowns WHERE fingerprint = ? AND expires_at > datetime("now", "utc")
            """, (fingerprint,))
            row = cursor.fetchone()
            if row:
                # Check if incident is still active (not resolved)
                inc_cursor = conn.execute("SELECT status FROM incidents WHERE id = ?", (row["incident_id"],))
                inc_row = inc_cursor.fetchone()
                active = inc_row and inc_row["status"] not in ("SOAK_VERIFIED", "AUTO_RESOLVED", "ESCALATED", "REVERTED")
                return {
                    "in_cooldown": True,
                    "incident_id": row["incident_id"],
                    "active": active,
                    "expires_at": row["expires_at"]
                }
            return {"in_cooldown": False, "incident_id": None, "active": False, "expires_at": None}
        finally:
            conn.close()


def clear_expired_cooldowns():
    with _db_lock:
        conn = get_connection()
        try:
            conn.execute("DELETE FROM cooldowns WHERE expires_at <= datetime('now', 'utc')")
            conn.commit()
        finally:
            conn.close()


# Past incidents operations
def search_past_incidents(query: str, limit: int = 5) -> list[dict]:
    with _db_lock:
        conn = get_connection()
        try:
            cursor = conn.execute("""
                SELECT * FROM past_incidents
                WHERE fingerprint LIKE ? OR title LIKE ? OR root_cause LIKE ? OR tags LIKE ?
                ORDER BY created_at DESC LIMIT ?
            """, (f"%{query}%", f"%{query}%", f"%{query}%", f"%{query}%", limit))
            return [dict(row) for row in cursor.fetchall()]
        finally:
            conn.close()


def add_past_incident(fingerprint: str, title: str, root_cause: str, fix_summary: str,
                      git_diff: str, tags: str) -> int:
    with _db_lock:
        conn = get_connection()
        try:
            cursor = conn.execute("""
                INSERT INTO past_incidents (fingerprint, title, root_cause, fix_summary, git_diff, tags, is_decoy, created_at)
                VALUES (?, ?, ?, ?, ?, ?, 0, ?)
            """, (fingerprint, title, root_cause, fix_summary, git_diff, tags, datetime.now(timezone.utc).isoformat()))
            conn.commit()
            return cursor.lastrowid
        finally:
            conn.close()


# Reset operations
def reset_database():
    """Clear all incidents, events, cooldowns - keep past_incidents."""
    with _db_lock:
        conn = get_connection()
        try:
            conn.execute("DELETE FROM incidents")
            conn.execute("DELETE FROM incident_events")
            conn.execute("DELETE FROM cooldowns")
            conn.commit()
        finally:
            conn.close()