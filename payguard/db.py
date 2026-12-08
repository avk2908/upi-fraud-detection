"""SQLite persistence: single source of truth shared by both interfaces."""
from __future__ import annotations

import contextlib
import json
import sqlite3
import threading
import uuid
from datetime import datetime, timezone
from typing import Any, Iterator

from payguard.paths import DB_PATH

SCHEMA = """
CREATE TABLE IF NOT EXISTS meta (key TEXT PRIMARY KEY, value TEXT);
CREATE TABLE IF NOT EXISTS settings (key TEXT PRIMARY KEY, value TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS runs (run_id TEXT PRIMARY KEY, started_at TEXT NOT NULL, seed INTEGER, label TEXT);
CREATE TABLE IF NOT EXISTS accounts (
  account_id TEXT PRIMARY KEY, kind TEXT NOT NULL, name TEXT NOT NULL, upi_id TEXT UNIQUE NOT NULL,
  phone TEXT, bank TEXT, city TEXT, kyc_status TEXT DEFAULT 'VERIFIED',
  balance REAL NOT NULL DEFAULT 0 CHECK (balance >= -0.0001), held REAL NOT NULL DEFAULT 0 CHECK (held >= -0.0001),
  per_txn_limit REAL DEFAULT 100000, daily_limit REAL DEFAULT 200000, pin TEXT,
  payments_paused INTEGER DEFAULT 0, avatar TEXT, category TEXT, created_at TEXT);
CREATE TABLE IF NOT EXISTS contacts (owner_id TEXT, contact_id TEXT, nickname TEXT, favourite INTEGER DEFAULT 0, PRIMARY KEY(owner_id, contact_id));
CREATE TABLE IF NOT EXISTS transactions (
  txn_id TEXT PRIMARY KEY, correlation_id TEXT NOT NULL, run_id TEXT, idempotency_key TEXT,
  sender_id TEXT NOT NULL, receiver_id TEXT NOT NULL, receiver_vpa TEXT, receiver_name TEXT, external INTEGER DEFAULT 0,
  amount REAL NOT NULL, currency TEXT DEFAULT 'INR', note TEXT, txn_type TEXT, channel TEXT, scenario_id TEXT, source TEXT,
  created_at TEXT NOT NULL, step REAL, status TEXT NOT NULL, outcome TEXT, decision TEXT, decision_source TEXT,
  reason_category TEXT, customer_message TEXT, reasons_json TEXT, features_json TEXT, signals_json TEXT,
  components_json TEXT, fusion_json TEXT, shap_json TEXT, policy_json TEXT, stages_json TEXT,
  risk_score REAL, risk_level TEXT, settlement_status TEXT DEFAULT 'NONE', hold_state TEXT DEFAULT 'NONE',
  authorised INTEGER DEFAULT 0, settled_at TEXT, processing_ms REAL, updated_at TEXT, auth_id TEXT);
CREATE INDEX IF NOT EXISTS ix_tx_sender ON transactions(sender_id, created_at);
CREATE INDEX IF NOT EXISTS ix_tx_receiver ON transactions(receiver_id);
CREATE INDEX IF NOT EXISTS ix_tx_created ON transactions(created_at);
CREATE TABLE IF NOT EXISTS idempotency (idem_key TEXT PRIMARY KEY, request_hash TEXT NOT NULL, txn_id TEXT NOT NULL, created_at TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS ledger (entry_id INTEGER PRIMARY KEY AUTOINCREMENT, txn_id TEXT, account_id TEXT, kind TEXT, amount REAL, balance_after REAL, held_after REAL, ts TEXT);
CREATE TABLE IF NOT EXISTS alerts (
  alert_id TEXT PRIMARY KEY, txn_id TEXT NOT NULL, account_id TEXT NOT NULL, risk_score REAL, severity TEXT NOT NULL,
  indicators_json TEXT, status TEXT NOT NULL, created_at TEXT NOT NULL, case_id TEXT, source TEXT DEFAULT 'POLICY', run_id TEXT);
CREATE TABLE IF NOT EXISTS cases (
  case_id TEXT PRIMARY KEY, alert_id TEXT, txn_id TEXT, account_id TEXT, status TEXT NOT NULL, priority TEXT NOT NULL,
  assignee TEXT, created_at TEXT NOT NULL, updated_at TEXT, resolved_at TEXT, outcome TEXT, resolution TEXT, run_id TEXT);
CREATE TABLE IF NOT EXISTS case_events (id INTEGER PRIMARY KEY AUTOINCREMENT, case_id TEXT, ts TEXT, actor TEXT, action TEXT, detail TEXT);
CREATE TABLE IF NOT EXISTS decisions (id INTEGER PRIMARY KEY AUTOINCREMENT, txn_id TEXT, ts TEXT, actor TEXT, action TEXT, reason TEXT, from_state TEXT, to_state TEXT);
CREATE TABLE IF NOT EXISTS audit (
  id INTEGER PRIMARY KEY AUTOINCREMENT, ts TEXT NOT NULL, run_id TEXT, actor TEXT, action TEXT NOT NULL,
  entity_type TEXT, entity_id TEXT, status TEXT, correlation_id TEXT, detail_json TEXT);
CREATE INDEX IF NOT EXISTS ix_audit_corr ON audit(correlation_id);
CREATE INDEX IF NOT EXISTS ix_audit_entity ON audit(entity_id);
CREATE TRIGGER IF NOT EXISTS audit_no_update BEFORE UPDATE ON audit BEGIN SELECT RAISE(ABORT, 'audit records are append-only'); END;
CREATE TRIGGER IF NOT EXISTS audit_no_delete BEFORE DELETE ON audit WHEN (SELECT value FROM meta WHERE key='allow_audit_purge') IS NOT '1'
  BEGIN SELECT RAISE(ABORT, 'audit records are append-only'); END;
CREATE TABLE IF NOT EXISTS notifications (id INTEGER PRIMARY KEY AUTOINCREMENT, account_id TEXT, ts TEXT, channel TEXT, title TEXT, body TEXT, txn_id TEXT, status TEXT, read INTEGER DEFAULT 0, kind TEXT);
CREATE TABLE IF NOT EXISTS sessions (id TEXT PRIMARY KEY, account_id TEXT, ts TEXT, device TEXT, ip TEXT, location TEXT, status TEXT);
CREATE TABLE IF NOT EXISTS auth_sessions (auth_id TEXT PRIMARY KEY, account_id TEXT, ts TEXT, expires_at REAL, failures INTEGER DEFAULT 0);
CREATE TABLE IF NOT EXISTS adapters (
  name TEXT PRIMARY KEY, label TEXT, enabled INTEGER DEFAULT 1, timeout_ms INTEGER, retries INTEGER, base_latency_ms INTEGER,
  failure_rate REAL DEFAULT 0, fail_next INTEGER DEFAULT 0, req_count INTEGER DEFAULT 0, ok_count INTEGER DEFAULT 0, fail_count INTEGER DEFAULT 0,
  last_success TEXT, last_error TEXT, last_latency_ms REAL, total_latency_ms REAL DEFAULT 0, status TEXT DEFAULT 'CONNECTED');
CREATE TABLE IF NOT EXISTS adapter_logs (id INTEGER PRIMARY KEY AUTOINCREMENT, ts TEXT, adapter TEXT, op TEXT, correlation_id TEXT, request TEXT, response TEXT, latency_ms REAL, status TEXT, attempt INTEGER);
"""

DATA_TABLES = ["transactions", "idempotency", "ledger", "alerts", "cases", "case_events", "decisions", "notifications",
               "sessions", "auth_sessions", "adapter_logs", "contacts", "accounts"]

_local = threading.local()


def utcnow() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="milliseconds")


def new_id(prefix: str) -> str:
    return f"{prefix}-{uuid.uuid4().hex[:10].upper()}"


def connect() -> sqlite3.Connection:
    conn = sqlite3.connect(DB_PATH, timeout=30, isolation_level=None)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA synchronous=NORMAL")
    return conn


def init_db() -> None:
    with contextlib.closing(connect()) as conn:
        conn.execute("PRAGMA journal_mode=WAL")  # persistent; set once, not per connection
        conn.executescript(SCHEMA)


def _conn() -> sqlite3.Connection:
    """One persistent connection per thread (opening a connection costs ~5-10 ms on Windows)."""
    c = getattr(_local, "conn", None)
    if c is None:
        c = _local.conn = connect()
    return c


@contextlib.contextmanager
def tx(immediate: bool = True) -> Iterator[sqlite3.Connection]:
    """Transaction-safe unit of work (BEGIN IMMEDIATE -> serialised writers). Nested use joins the outer transaction."""
    conn = _conn()
    if conn.in_transaction:
        yield conn
        return
    try:
        conn.execute("BEGIN IMMEDIATE" if immediate else "BEGIN")
        yield conn
        conn.execute("COMMIT")
    except BaseException:
        with contextlib.suppress(Exception):
            conn.execute("ROLLBACK")
        raise


@contextlib.contextmanager
def read() -> Iterator[sqlite3.Connection]:
    yield _conn()


def q(sql: str, params: tuple | list = ()) -> list[dict[str, Any]]:
    with read() as conn:
        return [dict(r) for r in conn.execute(sql, params).fetchall()]


def q1(sql: str, params: tuple | list = ()) -> dict[str, Any] | None:
    rows = q(sql, params)
    return rows[0] if rows else None


def jdump(value: Any) -> str:
    return json.dumps(value, default=str)


def jload(value: str | None, default: Any = None) -> Any:
    if not value:
        return default
    try:
        return json.loads(value)
    except Exception:
        return default


def audit(conn: sqlite3.Connection | None, action: str, *, actor: str = "SYSTEM", entity_type: str | None = None,
          entity_id: str | None = None, status: str = "OK", correlation_id: str | None = None,
          run_id: str | None = None, detail: Any = None) -> dict[str, Any]:
    """Append an audit row. Pass an open connection to make it part of the caller's transaction."""
    row = {"ts": utcnow(), "run_id": run_id or get_meta("run_id", conn), "actor": actor, "action": action,
           "entity_type": entity_type, "entity_id": entity_id, "status": status, "correlation_id": correlation_id,
           "detail_json": jdump(detail) if detail is not None else None}
    sql = "INSERT INTO audit(ts,run_id,actor,action,entity_type,entity_id,status,correlation_id,detail_json) VALUES (:ts,:run_id,:actor,:action,:entity_type,:entity_id,:status,:correlation_id,:detail_json)"
    if conn is not None:
        row["id"] = conn.execute(sql, row).lastrowid
    else:
        with tx() as c:
            row["id"] = c.execute(sql, row).lastrowid
    return row


def get_meta(key: str, conn: sqlite3.Connection | None = None, default: str | None = None) -> str | None:
    if conn is not None:
        r = conn.execute("SELECT value FROM meta WHERE key=?", (key,)).fetchone()
    else:
        with read() as c:
            r = c.execute("SELECT value FROM meta WHERE key=?", (key,)).fetchone()
    return r[0] if r else default


def set_meta(conn: sqlite3.Connection, key: str, value: str) -> None:
    conn.execute("INSERT INTO meta(key,value) VALUES (?,?) ON CONFLICT(key) DO UPDATE SET value=excluded.value", (key, value))


def get_setting(key: str, default: Any = None) -> Any:
    r = q1("SELECT value FROM settings WHERE key=?", (key,))
    return jload(r["value"], default) if r else default


def set_setting(key: str, value: Any, conn: sqlite3.Connection | None = None) -> None:
    sql = "INSERT INTO settings(key,value) VALUES (?,?) ON CONFLICT(key) DO UPDATE SET value=excluded.value"
    if conn is not None:
        conn.execute(sql, (key, jdump(value)))
    else:
        with tx() as c:
            c.execute(sql, (key, jdump(value)))
