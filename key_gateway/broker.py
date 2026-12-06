"""Scoped-key broker: issue, verify, consume, revoke keys backed by SQLite."""
import sqlite3
import secrets
import time
import uuid
from pathlib import Path
from typing import Optional, Dict, Any
import threading

DB_PATH = Path(__file__).parent / "broker.db"
_DB_LOCK = threading.Lock()


def _conn() -> sqlite3.Connection:
    c = sqlite3.connect(DB_PATH, check_same_thread=False)
    c.row_factory = sqlite3.Row
    return c


def init_db() -> None:
    with _DB_LOCK:
        c = _conn()
        try:
            c.execute("""
                CREATE TABLE IF NOT EXISTS scoped_keys (
                    key_id TEXT PRIMARY KEY,
                    key_hash TEXT NOT NULL UNIQUE,
                    task_id TEXT NOT NULL,
                    ttl_seconds INTEGER NOT NULL,
                    max_calls INTEGER NOT NULL,
                    calls_used INTEGER DEFAULT 0,
                    issued_at INTEGER NOT NULL,
                    expires_at INTEGER NOT NULL,
                    revoked INTEGER DEFAULT 0
                )
            """)
            c.execute("CREATE INDEX IF NOT EXISTS idx_scoped_keys_task ON scoped_keys(task_id)")
            c.execute("CREATE INDEX IF NOT EXISTS idx_scoped_keys_expires ON scoped_keys(expires_at)")
            c.commit()
        finally:
            c.close()


def _hash_key(key: str) -> str:
    import hashlib
    return hashlib.sha256(key.encode()).hexdigest()


def issue_scoped_key(task_id: str, ttl_seconds: int, max_calls: int) -> Dict[str, Any]:
    """Issue a new scoped key. Returns dict with key_id, scoped_key (plaintext, shown once), and metadata."""
    init_db()
    key_id = f"sk_scoped_{secrets.token_urlsafe(24)}"
    key_hash = _hash_key(key_id)
    now = int(time.time())
    expires_at = now + ttl_seconds

    with _DB_LOCK:
        c = _conn()
        try:
            c.execute("""
                INSERT INTO scoped_keys (key_id, key_hash, task_id, ttl_seconds, max_calls, calls_used, issued_at, expires_at, revoked)
                VALUES (?, ?, ?, ?, ?, 0, ?, ?, 0)
            """, (key_id, key_hash, task_id, ttl_seconds, max_calls, now, expires_at))
            c.commit()
        finally:
            c.close()

    return {
        "key_id": key_id,
        "scoped_key": key_id,  # same format, plaintext shown once
        "task_id": task_id,
        "ttl_seconds": ttl_seconds,
        "max_calls": max_calls,
        "issued_at": now,
        "expires_at": expires_at,
    }


def verify_and_consume(scoped_key: str, task_id: str) -> Dict[str, Any]:
    """Verify a scoped key and consume 1 call. Returns dict with ok=True/False and details."""
    init_db()
    key_hash = _hash_key(scoped_key)
    now = int(time.time())

    with _DB_LOCK:
        c = _conn()
        try:
            row = c.execute("""
                SELECT * FROM scoped_keys WHERE key_hash = ?
            """, (key_hash,)).fetchone()

            if not row:
                return {"ok": False, "error": "invalid_key", "message": "Invalid or unknown scoped key"}

            if row["revoked"]:
                return {"ok": False, "error": "revoked", "message": "Scoped key has been revoked"}

            if row["task_id"] != task_id:
                return {"ok": False, "error": "wrong_task", "message": f"Key not authorized for task {task_id}"}

            if row["expires_at"] <= now:
                return {"ok": False, "error": "expired", "message": "Scoped key has expired"}

            if row["calls_used"] >= row["max_calls"]:
                return {"ok": False, "error": "budget_exceeded", "message": "Scoped key call budget exhausted"}

            # Consume 1 call
            c.execute("""
                UPDATE scoped_keys SET calls_used = calls_used + 1 WHERE key_hash = ?
            """, (key_hash,))
            c.commit()

            return {
                "ok": True,
                "key_id": row["key_id"],
                "task_id": row["task_id"],
                "calls_remaining": row["max_calls"] - row["calls_used"] - 1,
            }
        finally:
            c.close()


def revoke_scoped_key(scoped_key: str) -> Dict[str, Any]:
    """Revoke a scoped key by its plaintext value."""
    init_db()
    key_hash = _hash_key(scoped_key)

    with _DB_LOCK:
        c = _conn()
        try:
            c.execute("UPDATE scoped_keys SET revoked = 1 WHERE key_hash = ?", (key_hash,))
            c.commit()
            return {"ok": True, "revoked": c.rowcount > 0}
        finally:
            c.close()


def get_key_info(scoped_key: str) -> Optional[Dict[str, Any]]:
    """Get key metadata without consuming."""
    init_db()
    key_hash = _hash_key(scoped_key)

    with _DB_LOCK:
        c = _conn()
        try:
            row = c.execute("SELECT * FROM scoped_keys WHERE key_hash = ?", (key_hash,)).fetchone()
            if not row:
                return None
            return dict(row)
        finally:
            c.close()


def cleanup_expired() -> int:
    """Delete expired/revoked keys older than 1 hour. Returns count deleted."""
    init_db()
    cutoff = int(time.time()) - 3600

    with _DB_LOCK:
        c = _conn()
        try:
            c.execute("DELETE FROM scoped_keys WHERE (revoked = 1 OR expires_at < ?) AND issued_at < ?", (int(time.time()), cutoff))
            c.commit()
            return c.rowcount
        finally:
            c.close()


if __name__ == "__main__":
    # Quick manual test
    init_db()
    print("Testing broker...")
    issued = issue_scoped_key("test-task-123", 300, 5)
    print(f"Issued: {issued['key_id']} for task {issued['task_id']}")

    result = verify_and_consume(issued["scoped_key"], "test-task-123")
    print(f"Verify 1: {result}")

    result = verify_and_consume(issued["scoped_key"], "test-task-123")
    print(f"Verify 2: {result}")

    result = verify_and_consume(issued["scoped_key"], "wrong-task")
    print(f"Wrong task: {result}")

    revoked = revoke_scoped_key(issued["scoped_key"])
    print(f"Revoked: {revoked}")

    result = verify_and_consume(issued["scoped_key"], "test-task-123")
    print(f"After revoke: {result}")