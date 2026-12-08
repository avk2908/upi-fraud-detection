"""Live feature engineering that mirrors ``src/preprocess.py`` (18 PaySim features).

History features use strictly prior events from the shared transaction store.
"""
from __future__ import annotations

import sqlite3
from datetime import datetime, timedelta
from typing import Any

from payguard import db

FEATURES = ["step", "type_enc", "amount", "oldbalanceOrg", "newbalanceOrig", "oldbalanceDest", "newbalanceDest",
            "orig_balance_error", "dest_balance_error", "zero_dest_after", "zero_orig_before", "sender_rolling_mean_amt",
            "amount_deviation", "sender_txn_count", "txn_gap", "receiver_novelty", "dest_frequency", "pair_count"]
SEQ_FEATURES = ["amount", "type_enc", "orig_balance_error", "dest_balance_error", "amount_deviation", "txn_gap"]
# Same alphabetical LabelEncoder order as src.preprocess.load_and_engineer
TYPES = {"CASH_IN": 0, "CASH_OUT": 1, "DEBIT": 2, "PAYMENT": 3, "TRANSFER": 4}

FEATURE_LABELS = {
    "step": "Time index (hours)", "type_enc": "Transaction type", "amount": "Payment amount",
    "oldbalanceOrg": "Sender balance before", "newbalanceOrig": "Sender balance after",
    "oldbalanceDest": "Recipient balance before", "newbalanceDest": "Recipient balance after",
    "orig_balance_error": "Sender balance inconsistency", "dest_balance_error": "Recipient balance inconsistency",
    "zero_dest_after": "Recipient balance zero after", "zero_orig_before": "Sender balance was zero",
    "sender_rolling_mean_amt": "Sender typical amount", "amount_deviation": "Deviation from typical amount",
    "sender_txn_count": "Sender prior transactions", "txn_gap": "Hours since last transaction",
    "receiver_novelty": "New beneficiary", "dest_frequency": "Recipient inbound frequency", "pair_count": "Prior payments to recipient",
}


def engineer(conn: sqlite3.Connection, *, txn_id: str, created_at: str, sender_id: str, receiver_id: str, amount: float,
             step: float, ptype: str, old_org: float, new_org: float, old_dest: float, new_dest: float,
             velocity_window_min: float = 2.0) -> tuple[dict[str, float], dict[str, Any], list[list[float]]]:
    agg = conn.execute(
        "SELECT COUNT(*) n, AVG(amount) mean_amt, MAX(step) last_step FROM transactions WHERE sender_id=? AND txn_id!=? AND features_json IS NOT NULL AND created_at<=?",
        (sender_id, txn_id, created_at)).fetchone()
    n_prior, mean_amt, last_step = int(agg["n"]), agg["mean_amt"], agg["last_step"]
    pair = conn.execute(
        "SELECT COUNT(*) FROM transactions WHERE sender_id=? AND receiver_id=? AND txn_id!=? AND settlement_status='SETTLED' AND created_at<=?",
        (sender_id, receiver_id, txn_id, created_at)).fetchone()[0]
    recv_freq = conn.execute(
        "SELECT COUNT(*) FROM transactions WHERE receiver_id=? AND txn_id!=? AND features_json IS NOT NULL AND created_at<=?",
        (receiver_id, txn_id, created_at)).fetchone()[0]
    mean_amt = float(mean_amt) if mean_amt is not None else 0.0
    gap = max(0.0, step - float(last_step)) if last_step is not None else 0.0
    f = {
        "step": step, "type_enc": float(TYPES.get(ptype, -1)), "amount": amount, "oldbalanceOrg": old_org,
        "newbalanceOrig": new_org, "oldbalanceDest": old_dest, "newbalanceDest": new_dest,
        "orig_balance_error": abs(old_org - amount - new_org), "dest_balance_error": abs(old_dest + amount - new_dest),
        "zero_dest_after": float(new_dest == 0), "zero_orig_before": float(old_org == 0),
        "sender_rolling_mean_amt": mean_amt, "amount_deviation": abs(amount - mean_amt) if n_prior else amount,
        "sender_txn_count": float(n_prior), "txn_gap": gap, "receiver_novelty": float(pair == 0),
        "dest_frequency": float(recv_freq), "pair_count": float(pair),
    }
    # Sequence: last 4 prior events + current (left-padded with first event by the model adapter).
    prev = conn.execute(
        "SELECT features_json FROM transactions WHERE sender_id=? AND txn_id!=? AND features_json IS NOT NULL AND created_at<=? ORDER BY created_at DESC LIMIT 4",
        (sender_id, txn_id, created_at)).fetchall()
    seq = [[float(db.jload(r[0], {}).get(k, 0.0)) for k in SEQ_FEATURES] for r in reversed(prev)]
    seq.append([float(f[k]) for k in SEQ_FEATURES])
    cutoff = (datetime.fromisoformat(created_at) - timedelta(minutes=velocity_window_min)).isoformat(timespec="milliseconds")
    vel = conn.execute(
        "SELECT COUNT(*) FROM transactions WHERE sender_id=? AND txn_id!=? AND created_at>=? AND created_at<=? AND outcome IS NOT 'FAILED' AND status!='DUPLICATE'",
        (sender_id, txn_id, cutoff, created_at)).fetchone()[0] + 1
    day_cut = (datetime.fromisoformat(created_at) - timedelta(hours=24)).isoformat(timespec="milliseconds")
    day_total = conn.execute(
        "SELECT COALESCE(SUM(amount),0) FROM transactions WHERE sender_id=? AND txn_id!=? AND created_at>=? AND created_at<=? AND (settlement_status='SETTLED' OR hold_state='HELD')",
        (sender_id, txn_id, day_cut, created_at)).fetchone()[0] + amount
    signals = {
        "new_beneficiary": pair == 0, "prior_transactions": n_prior, "typical_amount": mean_amt,
        "amount_ratio": (amount / mean_amt) if (n_prior >= 3 and mean_amt > 0) else None,
        "velocity": int(vel), "velocity_window_min": velocity_window_min, "day_total": float(day_total), "cold_start_sequence": len(seq) < 5,
    }
    return f, signals, seq
