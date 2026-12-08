"""Customer-facing read models. Deliberately exposes NO model scores, weights or feature internals."""
from __future__ import annotations

from datetime import datetime, timedelta, timezone
from typing import Any

from payguard import db, policy

FRIENDLY = {
    "PAYMENT_INITIATED": "Payment initiated", "RISK_ASSESSMENT_GENERATED": "Security checks completed", "PAYMENT_APPROVED": "Approved",
    "PAYMENT_SENT_FOR_REVIEW": "Sent for a security review", "TRANSACTION_PLACED_ON_HOLD": "Placed on hold for a security check", "FUNDS_HELD": "Amount reserved in your account",
    "PAYMENT_SETTLED": "Payment completed", "HOLD_RELEASED": "Reserved amount returned to your balance", "ANALYST_ACTION": "Reviewed by our security team",
    "NOTIFICATION_SENT": "You were notified", "PAYMENT_FAILED": "Technical problem - no money moved", "PAYMENT_DECLINED": "Payment declined",
}


def public_txn(t: dict[str, Any], detail: bool = False) -> dict[str, Any]:
    codes = (db.jload(t.get("policy_json"), {}) or {}).get("customer_codes", [])
    why = [policy.CUSTOMER_TEXT[c] for c in codes if c in policy.CUSTOMER_TEXT]
    if t.get("reason_category") == "INSUFFICIENT_FUNDS":
        why = ["your available balance was too low"]
    out = {"txn_id": t["txn_id"], "reference": t["txn_id"], "receiver_name": t["receiver_name"], "receiver_vpa": t["receiver_vpa"], "amount": t["amount"], "created_at": t["created_at"],
           "status": t["status"], "outcome": t["outcome"], "message": t["customer_message"], "note": t["note"], "channel": t["channel"], "reason_category": t["reason_category"],
           "why": why if t["outcome"] in ("UNDER_REVIEW", "ON_HOLD", "DECLINED") else [], "settled": t["settlement_status"] == "SETTLED", "funds_reserved": t["hold_state"] == "HELD",
           "in_progress": t["outcome"] is None, "source": t["source"]}
    if detail:
        steps = []
        auth = db.q1("SELECT ts FROM auth_sessions WHERE auth_id=?", (t.get("auth_id") or "",))
        for a in db.q("SELECT ts, action, detail_json FROM audit WHERE correlation_id=? ORDER BY id", (t["correlation_id"],)):
            if a["action"] in FRIENDLY:
                steps.append({"ts": a["ts"], "label": FRIENDLY[a["action"]]})
                if a["action"] == "PAYMENT_INITIATED" and auth:
                    steps.insert(0, {"ts": auth["ts"], "label": "You confirmed with your UPI PIN"})
        out["journey"] = steps
        # generic progress only - model/stage names are an internal detail
        st = {k: v.get("status") for k, v in (db.jload(t.get("stages_json"), {}) or {}).items()}
        final = {"complete", "skipped", "unavailable", "failed"}
        groups = [("verify", ["initiated", "validation"]), ("security", ["features", "xgboost", "isolation_forest", "lstm", "hgnn", "fusion"]),
                  ("policy", ["policy"]), ("complete", ["execution"])]
        out["progress"] = [{"key": g, "state": "done" if all(st.get(k) in final for k in ks) else "active" if any(st.get(k) for k in ks) else "waiting"} for g, ks in groups]
    return out


def home(account_id: str) -> dict[str, Any] | None:
    a = db.q1("SELECT * FROM accounts WHERE account_id=? AND kind='customer'", (account_id,))
    if not a:
        return None
    now = datetime.now(timezone.utc)
    since = (now - timedelta(days=30)).isoformat()
    sent = db.q("SELECT t.*, r.category AS rcat FROM transactions t LEFT JOIN accounts r ON r.account_id=t.receiver_id WHERE t.sender_id=? ORDER BY t.created_at DESC", (account_id,))
    spent = [t for t in sent if t["settlement_status"] == "SETTLED" and t["created_at"] >= since]
    cats: dict[str, float] = {}
    for t in spent:
        cats[t["rcat"] or "Transfers"] = cats.get(t["rcat"] or "Transfers", 0) + t["amount"]
    daily = {(now - timedelta(days=i)).strftime("%d %b"): 0.0 for i in range(13, -1, -1)}
    for t in spent:
        k = datetime.fromisoformat(t["created_at"]).strftime("%d %b")
        if k in daily:
            daily[k] += t["amount"]
    contacts = db.q("SELECT c.favourite, a.account_id, a.name, a.upi_id, a.kind FROM contacts c JOIN accounts a ON a.account_id=c.contact_id WHERE c.owner_id=? ORDER BY c.favourite DESC, a.name", (account_id,))
    return {"profile": {k: a[k] for k in ("account_id", "name", "upi_id", "phone", "bank", "city", "kyc_status", "category", "payments_paused", "per_txn_limit", "daily_limit")},
            "balance": a["balance"], "held": a["held"], "available": a["balance"] - a["held"],
            "recent": [public_txn(t) for t in sent[:8]], "favourites": [c for c in contacts if c["favourite"] or c["kind"] == "customer"], "merchants": [c for c in contacts if c["kind"] == "merchant"],
            "summary": {"spent_30d": sum(t["amount"] for t in spent), "payments_30d": len(spent), "categories": [{"name": k, "value": v} for k, v in sorted(cats.items(), key=lambda x: -x[1])],
                        "daily": [{"day": k, "value": v} for k, v in daily.items()]},
            "notifications": db.q("SELECT id, ts, title, body, txn_id, kind, read FROM notifications WHERE account_id=? ORDER BY id DESC LIMIT 20", (account_id,)),
            "unread": db.q1("SELECT COUNT(*) n FROM notifications WHERE account_id=? AND read=0", (account_id,))["n"], "security": security(account_id, brief=True)}


def security(account_id: str, brief: bool = False) -> dict[str, Any]:
    a = db.q1("SELECT * FROM accounts WHERE account_id=?", (account_id,))
    pending = db.q("SELECT * FROM transactions WHERE sender_id=? AND status IN ('UNDER_REVIEW','ON_HOLD') ORDER BY created_at DESC", (account_id,))
    unusual = db.q("SELECT * FROM transactions WHERE sender_id=? AND source!='seed' AND (status IN ('UNDER_REVIEW','ON_HOLD') OR reason_category IN ('FRAUD_RISK','POLICY_RULE','ANALYST_REJECTED','POLICY_LIMIT') "
                   "OR decision_source IN ('RULE','MODEL','FALLBACK','ANALYST')) ORDER BY created_at DESC LIMIT 8", (account_id,))
    alerts = db.q("SELECT * FROM alerts WHERE account_id=? AND status NOT IN ('RESOLVED','FALSE_POSITIVE') ORDER BY created_at DESC", (account_id,))
    if a["payments_paused"]:
        status, label = "PROTECTED_PAUSED", "Payments paused by you"
    elif pending or alerts:
        status, label = "ATTENTION", "We're reviewing recent activity"
    elif a["kyc_status"] != "VERIFIED":
        status, label = "ACTION_NEEDED", "Complete your KYC to raise limits"
    else:
        status, label = "SECURE", "Your account is protected"
    out = {"status": status, "label": label, "pending_reviews": len(pending), "active_alerts": len(alerts)}
    if brief:
        return out
    out.update({"unusual_activity": [public_txn(t) for t in unusual],
                "alerts": [{"alert_id": x["alert_id"], "created_at": x["created_at"], "txn_id": x["txn_id"], "text": "We're checking a payment on your account. No action needed unless you don't recognise it."
                            if x["source"] != "CUSTOMER_REPORT" else "You reported a payment you don't recognise. Our team is investigating.", "status": "UNDER INVESTIGATION" if x["case_id"] else "OPEN"} for x in alerts],
                "sessions": db.q("SELECT * FROM sessions WHERE account_id=? ORDER BY ts DESC LIMIT 6", (account_id,)),
                "protection": {"payments_paused": bool(a["payments_paused"]), "per_txn_limit": a["per_txn_limit"], "daily_limit": a["daily_limit"], "kyc_status": a["kyc_status"]}})
    return out


def lookup(sender_id: str, vpa: str) -> dict[str, Any]:
    vpa = vpa.strip()
    row = db.q1("SELECT account_id,name,upi_id,kind,kyc_status FROM accounts WHERE lower(upi_id)=lower(?)", (vpa,))
    if row:
        paid = db.q1("SELECT COUNT(*) n FROM transactions WHERE sender_id=? AND receiver_id=? AND settlement_status='SETTLED'", (sender_id, row["account_id"]))["n"]
        return {"found": True, "internal": True, "name": row["name"], "vpa": row["upi_id"], "kind": row["kind"], "verified": True, "known": paid > 0, "payments": paid}
    from payguard.adapters import VPA_RE
    if not VPA_RE.match(vpa):
        return {"found": False, "reason": "That doesn't look like a valid UPI ID (name@bank)"}
    if vpa.lower().endswith("@payguard"):
        return {"found": False, "reason": "No PAYGUARD account exists with this UPI ID"}
    return {"found": True, "internal": False, "name": None, "vpa": vpa, "kind": "external", "verified": False, "known": False, "payments": 0,
            "warning": "This UPI ID is outside the PAYGUARD network (simulated) and its name cannot be verified."}
