"""Atomic ledger operations. Every function runs inside the caller's BEGIN IMMEDIATE transaction."""
from __future__ import annotations

import sqlite3
from typing import Any

from payguard import db

TXN_FIELDS = {"status", "outcome", "decision", "decision_source", "reason_category", "customer_message", "reasons_json",
              "policy_json", "authorised", "updated_at", "processing_ms", "stages_json"}


class BusinessError(Exception):
    """A domain rejection (not a connector fault): never retried, never counted as a connector failure."""


class InsufficientFunds(BusinessError):
    pass


class InvalidState(BusinessError):
    pass


def _apply_fields(conn: sqlite3.Connection, txn_id: str, fields: dict[str, Any]) -> None:
    bad = set(fields) - TXN_FIELDS
    if bad:
        raise ValueError(f"unsupported txn fields: {bad}")
    if fields:
        sets = ", ".join(f"{k}=?" for k in fields)
        conn.execute(f"UPDATE transactions SET {sets} WHERE txn_id=?", [*fields.values(), txn_id])


def _entry(conn, txn_id, account_id, kind, amount):
    row = conn.execute("SELECT balance, held FROM accounts WHERE account_id=?", (account_id,)).fetchone()
    conn.execute("INSERT INTO ledger(txn_id,account_id,kind,amount,balance_after,held_after,ts) VALUES (?,?,?,?,?,?,?)",
                 (txn_id, account_id, kind, amount, row["balance"], row["held"], db.utcnow()))


def place_hold(conn: sqlite3.Connection, txn: dict[str, Any], fields: dict[str, Any]) -> dict[str, Any]:
    """Authorisation hold: reserves funds. Does NOT move money (no settlement)."""
    cur = conn.execute("UPDATE accounts SET held=held+? WHERE account_id=? AND balance-held>=?", (txn["amount"], txn["sender_id"], txn["amount"]))
    if cur.rowcount != 1:
        raise InsufficientFunds()
    _entry(conn, txn["txn_id"], txn["sender_id"], "HOLD", txn["amount"])
    conn.execute("UPDATE transactions SET hold_state='HELD', settlement_status='NONE' WHERE txn_id=?", (txn["txn_id"],))
    _apply_fields(conn, txn["txn_id"], {**fields, "updated_at": db.utcnow()})
    return {"hold": txn["amount"]}


def settle(conn: sqlite3.Connection, txn: dict[str, Any], fields: dict[str, Any], from_hold: bool) -> dict[str, Any]:
    """Debit sender, credit receiver (if internal) and release the hold - all or nothing."""
    cur_state = conn.execute("SELECT settlement_status, hold_state FROM transactions WHERE txn_id=?", (txn["txn_id"],)).fetchone()
    if cur_state["settlement_status"] == "SETTLED":
        raise InvalidState("transaction already settled")
    if from_hold:
        if cur_state["hold_state"] != "HELD":
            raise InvalidState("transaction has no active hold")
        cur = conn.execute("UPDATE accounts SET held=held-?, balance=balance-? WHERE account_id=? AND held>=? AND balance>=?",
                           (txn["amount"], txn["amount"], txn["sender_id"], txn["amount"], txn["amount"]))
    else:
        cur = conn.execute("UPDATE accounts SET balance=balance-? WHERE account_id=? AND balance-held>=?", (txn["amount"], txn["sender_id"], txn["amount"]))
    if cur.rowcount != 1:
        raise InsufficientFunds()
    _entry(conn, txn["txn_id"], txn["sender_id"], "DEBIT", txn["amount"])
    receiver = conn.execute("SELECT account_id FROM accounts WHERE account_id=?", (txn["receiver_id"],)).fetchone()
    if receiver:
        conn.execute("UPDATE accounts SET balance=balance+? WHERE account_id=?", (txn["amount"], txn["receiver_id"]))
        _entry(conn, txn["txn_id"], txn["receiver_id"], "CREDIT", txn["amount"])
    now = db.utcnow()
    conn.execute("UPDATE transactions SET settlement_status='SETTLED', hold_state=?, settled_at=? WHERE txn_id=?",
                 ("RELEASED" if from_hold else "NONE", now, txn["txn_id"]))
    _apply_fields(conn, txn["txn_id"], {**fields, "updated_at": now})
    return {"credited_internal": bool(receiver)}


def release_hold(conn: sqlite3.Connection, txn: dict[str, Any], fields: dict[str, Any]) -> None:
    """Return reserved funds to available balance. Balance itself is untouched."""
    state = conn.execute("SELECT hold_state FROM transactions WHERE txn_id=?", (txn["txn_id"],)).fetchone()
    if state["hold_state"] != "HELD":
        raise InvalidState("transaction has no active hold")
    cur = conn.execute("UPDATE accounts SET held=held-? WHERE account_id=? AND held>=?", (txn["amount"], txn["sender_id"], txn["amount"]))
    if cur.rowcount != 1:
        raise InvalidState("hold inconsistent with account")
    _entry(conn, txn["txn_id"], txn["sender_id"], "RELEASE", txn["amount"])
    conn.execute("UPDATE transactions SET hold_state='RELEASED', settlement_status='NONE' WHERE txn_id=?", (txn["txn_id"],))
    _apply_fields(conn, txn["txn_id"], {**fields, "updated_at": db.utcnow()})


def finalize_no_money(conn: sqlite3.Connection, txn_id: str, fields: dict[str, Any]) -> None:
    """Declined / failed: terminal state, balances untouched."""
    _apply_fields(conn, txn_id, {**fields, "updated_at": db.utcnow()})
