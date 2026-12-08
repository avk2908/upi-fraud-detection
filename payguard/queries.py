"""Read models for the operations centre. Every figure is aggregated from stored rows."""
from __future__ import annotations

import csv
import io
import json
from collections import Counter, defaultdict
from datetime import datetime
from typing import Any

import numpy as np
import pandas as pd

from payguard import db
from payguard.paths import RESULTS, SURROGATE_DIR
from payguard.service import summary, load_txn

LIVE = "t.source != 'seed'"


def _filters(f: dict[str, Any] | None, alias: str = "t") -> tuple[str, list[Any]]:
    f = f or {}
    clauses, params = [f"{alias}.source != 'seed'"], []
    if f.get("date_from"):
        clauses.append(f"{alias}.created_at >= ?"); params.append(f["date_from"])
    if f.get("date_to"):
        clauses.append(f"{alias}.created_at <= ?"); params.append(f["date_to"] + ("T23:59:59.999" if len(f["date_to"]) == 10 else ""))
    if f.get("account"):
        clauses.append(f"({alias}.sender_id=? OR {alias}.receiver_id=?)"); params += [f["account"]] * 2
    if f.get("scenario"):
        clauses.append(f"{alias}.scenario_id=?"); params.append(f["scenario"])
    return " AND ".join(clauses), params


def _txns(f=None, extra: str = "", params: list | None = None, limit: int | None = None, order: str = "t.created_at DESC") -> list[dict[str, Any]]:
    where, p = _filters(f)
    sql = (f"SELECT t.*, s.name AS sender_name FROM transactions t LEFT JOIN accounts s ON s.account_id=t.sender_id WHERE {where} {extra} ORDER BY {order}"
           + (f" LIMIT {int(limit)}" if limit else ""))
    return db.q(sql, p + (params or []))


def _bucket(rows: list[dict[str, Any]], key: str = "created_at") -> tuple[str, str]:
    if not rows:
        return "minute", "%H:%M"
    ts = sorted(datetime.fromisoformat(r[key]) for r in rows)
    span = (ts[-1] - ts[0]).total_seconds()
    return ("minute", "%H:%M") if span < 6 * 3600 else ("hour", "%d %b %H:00") if span < 5 * 86400 else ("day", "%d %b")


def _group_time(rows, key="created_at"):
    unit, fmt = _bucket(rows, key)
    out: dict[str, dict[str, Any]] = {}
    for r in sorted(rows, key=lambda x: x[key]):
        d = datetime.fromisoformat(r[key])
        d = d.replace(second=0, microsecond=0) if unit == "minute" else d.replace(minute=0, second=0, microsecond=0) if unit == "hour" else d.replace(hour=0, minute=0, second=0, microsecond=0)
        b = out.setdefault(d.strftime(fmt), {"bucket": d.strftime(fmt), "ts": d.isoformat(), "rows": []})
        b["rows"].append(r)
    return unit, list(out.values())


def overview(f=None) -> dict[str, Any]:
    rows = _txns(f)
    n = len(rows)
    scored = [r["risk_score"] for r in rows if r["risk_score"] is not None]
    by_status = Counter(r["status"] for r in rows)
    alerts = db.q("SELECT a.* FROM alerts a JOIN transactions t ON t.txn_id=a.txn_id WHERE " + _filters(f)[0], _filters(f)[1])
    active_cases = db.q1("SELECT COUNT(*) n FROM cases WHERE status IN ('OPEN','UNDER_INVESTIGATION','ESCALATED')")["n"]
    in_flight = sum(by_status[s] for s in ("INITIATED", "VALIDATING", "SCORING"))
    finished = n - in_flight
    kpis = {
        "total_transactions": n, "total_value": sum(r["amount"] for r in rows), "approved": by_status["SETTLED"], "under_review": by_status["UNDER_REVIEW"],
        "on_hold": by_status["ON_HOLD"], "declined": by_status["DECLINED"], "failed": by_status["FAILED"], "in_flight": in_flight,
        "fraud_alerts": len(alerts), "active_investigations": active_cases, "avg_risk_score": float(np.mean(scored)) if scored else None, "scored_transactions": len(scored),
        "processing_success_rate": (1 - by_status["FAILED"] / finished) if finished else None,
        "approval_rate": (by_status["SETTLED"] / finished) if finished else None,
    }
    unit, groups = _group_time(rows)
    volume = [{"bucket": g["bucket"], "count": len(g["rows"]), "value": sum(x["amount"] for x in g["rows"]),
               "approved": sum(x["status"] == "SETTLED" for x in g["rows"]), "pending": sum(x["status"] in ("UNDER_REVIEW", "ON_HOLD") for x in g["rows"]),
               "declined": sum(x["status"] in ("DECLINED", "FAILED") for x in g["rows"])} for g in groups]
    ids_by_bucket = {g["bucket"]: {x["txn_id"] for x in g["rows"]} for g in groups}
    alert_trend = [{"bucket": b, "alerts": sum(a["txn_id"] in ids for a in alerts),
                    **{sev: sum(a["txn_id"] in ids and a["severity"] == sev for a in alerts) for sev in ("CRITICAL", "HIGH", "MEDIUM", "LOW")}} for b, ids in ids_by_bucket.items()]
    risk_dist = Counter((r["risk_level"] or "UNAVAILABLE") for r in rows if r["outcome"] and r["decision"] not in (None,) and r["features_json"])
    decision_dist = Counter(r["outcome"] or "IN_FLIGHT" for r in rows)
    high = [summary(r) for r in rows if (r["risk_level"] in ("HIGH", "CRITICAL")) or r["status"] in ("ON_HOLD",) or (r["status"] == "UNDER_REVIEW")][:8]
    events = db.q("SELECT * FROM audit WHERE action != 'CONNECTOR_INTERACTION' ORDER BY id DESC LIMIT 14")
    return {"kpis": kpis, "volume": volume, "bucket_unit": unit, "alert_trend": alert_trend, "risk_distribution": dict(risk_dist), "decision_distribution": dict(decision_dist),
            "recent_high_risk": high, "events": events, "run_id": db.get_meta("run_id")}


def transactions(f=None, q: str | None = None, status: str | None = None, level: str | None = None, sort: str = "time", limit: int = 200) -> list[dict[str, Any]]:
    extra, params = "", []
    if q:
        extra += " AND (t.txn_id LIKE ? OR t.sender_id LIKE ? OR t.receiver_id LIKE ? OR s.name LIKE ? OR t.receiver_name LIKE ? OR t.correlation_id LIKE ? OR t.receiver_vpa LIKE ?)"
        params += [f"%{q}%"] * 7
    if status:
        extra += " AND t.status=?"; params.append(status)
    if level:
        extra += " AND " + ("t.risk_level IS NULL" if level == "UNAVAILABLE" else "t.risk_level=?")
        if level != "UNAVAILABLE": params.append(level)
    order = {"risk": "t.risk_score IS NULL, t.risk_score DESC", "amount": "t.amount DESC", "time": "t.created_at DESC"}.get(sort, "t.created_at DESC")
    return [summary(r) for r in _txns(f, extra, params, limit, order)]


def transaction_detail(txn_id: str) -> dict[str, Any] | None:
    t = load_txn(txn_id)
    if not t:
        return None
    rcv = db.q1("SELECT account_id,name,upi_id,kind,kyc_status FROM accounts WHERE account_id=?", (t["receiver_id"],))
    d = summary(t)
    d.update({"note": t["note"], "customer_message": t["customer_message"], "features": db.jload(t["features_json"]), "signals": db.jload(t["signals_json"]),
              "components": db.jload(t["components_json"]), "fusion": db.jload(t["fusion_json"]), "shap": db.jload(t["shap_json"]), "policy": db.jload(t["policy_json"]),
              "reasons": db.jload(t["reasons_json"], []), "stages": db.jload(t["stages_json"], {}), "receiver": rcv, "idempotency_key": t["idempotency_key"],
              "decisions": db.q("SELECT * FROM decisions WHERE txn_id=? ORDER BY id", (txn_id,)),
              "alerts": db.q("SELECT * FROM alerts WHERE txn_id=? ORDER BY created_at", (txn_id,)),
              "cases": db.q("SELECT * FROM cases WHERE txn_id=? ORDER BY created_at", (txn_id,)),
              "ledger": db.q("SELECT * FROM ledger WHERE txn_id=? ORDER BY entry_id", (txn_id,)),
              "audit": db.q("SELECT * FROM audit WHERE correlation_id=? AND action != 'CONNECTOR_INTERACTION' ORDER BY id", (t["correlation_id"],)),
              "connector_calls": db.q("SELECT ts,adapter,op,latency_ms,status,attempt FROM adapter_logs WHERE correlation_id=? ORDER BY id", (t["correlation_id"],)),
              "authorised": bool(t["authorised"]), "settled_at": t["settled_at"]})
    for a in d["alerts"]:
        a["indicators"] = db.jload(a.pop("indicators_json"), [])
    return d


def alerts(status: str | None = None, severity: str | None = None, limit: int = 200) -> list[dict[str, Any]]:
    sql = "SELECT a.*, s.name AS account_name, t.amount, t.status AS txn_status, t.receiver_name FROM alerts a JOIN transactions t ON t.txn_id=a.txn_id LEFT JOIN accounts s ON s.account_id=a.account_id WHERE 1=1"
    p: list[Any] = []
    if status:
        sql += " AND a.status=?"; p.append(status)
    if severity:
        sql += " AND a.severity=?"; p.append(severity)
    rows = db.q(sql + " ORDER BY a.created_at DESC LIMIT ?", p + [limit])
    for r in rows:
        r["indicators"] = db.jload(r.pop("indicators_json"), [])
    return rows


def cases(status: str | None = None) -> list[dict[str, Any]]:
    sql = ("SELECT c.*, a.severity, a.risk_score, t.amount, t.status AS txn_status, t.receiver_name, s.name AS account_name FROM cases c LEFT JOIN alerts a ON a.alert_id=c.alert_id "
           "LEFT JOIN transactions t ON t.txn_id=c.txn_id LEFT JOIN accounts s ON s.account_id=c.account_id")
    return db.q(sql + (" WHERE c.status=?" if status else "") + " ORDER BY c.created_at DESC", [status] if status else [])


def case_detail(case_id: str) -> dict[str, Any] | None:
    c = db.q1("SELECT * FROM cases WHERE case_id=?", (case_id,))
    if not c:
        return None
    c["events"] = db.q("SELECT * FROM case_events WHERE case_id=? ORDER BY id", (case_id,))
    c["alert"] = (alerts_for(c["alert_id"]) or [None])[0]
    c["transaction"] = transaction_detail(c["txn_id"])
    c["audit"] = db.q("SELECT * FROM audit WHERE entity_id=? ORDER BY id", (case_id,))
    return c


def alerts_for(alert_id: str):
    rows = db.q("SELECT * FROM alerts WHERE alert_id=?", (alert_id,))
    for r in rows:
        r["indicators"] = db.jload(r.pop("indicators_json"), [])
    return rows


def accounts() -> list[dict[str, Any]]:
    out = []
    for a in db.q("SELECT * FROM accounts ORDER BY kind DESC, account_id"):
        st = db.q1("SELECT COUNT(*) n, AVG(amount) avg, SUM(amount) total, AVG(risk_score) risk, MAX(risk_score) maxrisk FROM transactions WHERE sender_id=? AND source!='seed'", (a["account_id"],))
        al = db.q1("SELECT COUNT(*) n FROM alerts WHERE account_id=? AND status NOT IN ('RESOLVED','FALSE_POSITIVE')", (a["account_id"],))
        out.append({k: a[k] for k in ("account_id", "kind", "name", "upi_id", "city", "kyc_status", "balance", "held", "category", "payments_paused")}
                   | {"live_txns": st["n"], "avg_live_amount": st["avg"], "avg_risk": st["risk"], "max_risk": st["maxrisk"], "active_alerts": al["n"]})
    return out


def account_detail(account_id: str) -> dict[str, Any] | None:
    a = db.q1("SELECT * FROM accounts WHERE account_id=?", (account_id,))
    if not a:
        return None
    a.pop("pin", None)
    sent = db.q("SELECT t.* FROM transactions t WHERE t.sender_id=? ORDER BY t.created_at DESC", (account_id,))
    recv = db.q("SELECT t.* FROM transactions t WHERE t.receiver_id=? ORDER BY t.created_at DESC", (account_id,))
    settled = [t for t in sent if t["settlement_status"] == "SETTLED"]
    days = max(1.0, (datetime.fromisoformat(sent[0]["created_at"]) - datetime.fromisoformat(sent[-1]["created_at"])).total_seconds() / 86400) if len(sent) > 1 else 1.0
    ben: dict[str, dict[str, Any]] = {}
    for t in sent:
        b = ben.setdefault(t["receiver_id"], {"receiver_id": t["receiver_id"], "name": t["receiver_name"], "vpa": t["receiver_vpa"], "external": bool(t["external"]), "payments": 0, "settled": 0, "total": 0.0, "first": t["created_at"], "last": t["created_at"]})
        b["payments"] += 1; b["settled"] += t["settlement_status"] == "SETTLED"; b["total"] += t["amount"]; b["first"] = min(b["first"], t["created_at"]); b["last"] = max(b["last"], t["created_at"])
    typical = float(np.mean([t["amount"] for t in settled])) if settled else None
    indicators = []
    for t in sent:
        if t["source"] == "seed":
            continue
        sig = db.jload(t["signals_json"], {}) or {}
        if sig.get("amount_ratio") and sig["amount_ratio"] >= 5:
            indicators.append({"txn_id": t["txn_id"], "type": "Amount deviation", "detail": f"{sig['amount_ratio']:.1f}× typical amount", "ts": t["created_at"]})
        if sig.get("new_beneficiary") and t["amount"] >= 10000:
            indicators.append({"txn_id": t["txn_id"], "type": "New beneficiary, high value", "detail": f"₹{t['amount']:,.0f} to {t['receiver_name']}", "ts": t["created_at"]})
        if sig.get("velocity", 0) >= 3:
            indicators.append({"txn_id": t["txn_id"], "type": "Velocity", "detail": f"{sig['velocity']} payments in {sig.get('velocity_window_min', 2):g} min", "ts": t["created_at"]})
    risk_hist = [{"txn_id": t["txn_id"], "ts": t["created_at"], "risk": t["risk_score"], "level": t["risk_level"], "decision": t["decision"], "amount": t["amount"],
                  "scores": {k: (db.jload(t["components_json"], {}).get(k) or {}).get("score") for k in ("xgboost", "isolation_forest", "lstm", "hgnn")}}
                 for t in reversed(sent) if t["source"] != "seed"]
    return {"account": a, "available": a["balance"] - a["held"], "sent_count": len(sent), "received_count": len(recv), "avg_amount": typical, "freq_per_day": len(sent) / days,
            "beneficiaries": sorted(ben.values(), key=lambda b: -b["payments"]), "indicators": indicators[-12:], "risk_history": risk_hist,
            "alerts": alerts(limit=500) and [x for x in alerts(limit=500) if x["account_id"] == account_id],
            "transactions": [summary(dict(t, sender_name=a["name"])) for t in sent[:60]], "incoming": [summary(t) for t in recv[:20]],
            "ledger": db.q("SELECT * FROM ledger WHERE account_id=? ORDER BY entry_id DESC LIMIT 30", (account_id,)),
            "sessions": db.q("SELECT * FROM sessions WHERE account_id=? ORDER BY ts DESC", (account_id,))}


def graph(account: str | None = None, limit: int = 120, include_seed: bool = False) -> dict[str, Any]:
    where = "1=1" if include_seed else "t.source!='seed'"
    params: list[Any] = []
    if account:
        where = "(t.sender_id=? OR t.receiver_id=?)"; params = [account, account]
        rows = db.q(f"SELECT t.* FROM transactions t WHERE {where} ORDER BY t.created_at DESC LIMIT ?", params + [limit])
    else:
        rows = db.q(f"SELECT t.* FROM transactions t WHERE {where} ORDER BY t.created_at DESC LIMIT ?", params + [limit])
    nodes: dict[str, dict[str, Any]] = {}
    edges = []
    accts = {a["account_id"]: a for a in db.q("SELECT account_id,name,kind,upi_id FROM accounts")}

    def acc(aid, name=None):
        if aid not in nodes:
            a = accts.get(aid)
            nodes[aid] = {"id": aid, "type": "account", "label": a["name"] if a else (name or aid), "kind": a["kind"] if a else "external", "upi_id": a["upi_id"] if a else aid.replace("EXT:", ""), "degree": 0}
        nodes[aid]["degree"] += 1
    for r in rows:
        acc(r["sender_id"]); acc(r["receiver_id"], r["receiver_name"])
        h = (db.jload(r["components_json"], {}) or {}).get("hgnn") or {}
        nodes[r["txn_id"]] = {"id": r["txn_id"], "type": "transaction", "label": f"₹{r['amount']:,.0f}", "amount": r["amount"], "status": r["status"], "risk": r["risk_score"], "level": r["risk_level"],
                              "decision": r["decision"], "hgnn_state": h.get("state", "not scored (seed history)" if r["source"] == "seed" else "unavailable"), "hgnn_score": h.get("score"), "ts": r["created_at"], "source": r["source"]}
        edges.append({"source": r["sender_id"], "target": r["txn_id"], "relation": "sends"})
        edges.append({"source": r["txn_id"], "target": r["receiver_id"], "relation": "receives"})
    return {"nodes": list(nodes.values()), "edges": edges, "focus": account,
            "note": "Structure: Account and Transaction nodes only (sender→transaction→receiver), exactly the node types the HGNN was trained on. Transaction-node colour shows the stored fused risk; HGNN scores are real model outputs computed on a rolling live graph, shown only where inference ran. Edges are relationships from stored data, not model predictions."}


def _research() -> dict[str, Any]:
    p = RESULTS / "final_summary.json"
    if not p.exists():
        return {}
    d = json.loads(p.read_text(encoding="utf-8"))
    d["class_distribution"] = pd.read_csv(RESULTS / "class_distribution.csv").to_dict("records") if (RESULTS / "class_distribution.csv").exists() else []
    return d


def model_analytics(f=None, models_desc: dict[str, Any] | None = None) -> dict[str, Any]:
    rows = _txns(f, "AND t.components_json IS NOT NULL")
    live: dict[str, Any] = {}
    for k in ("xgboost", "isolation_forest", "lstm", "hgnn"):
        sc = [(db.jload(r["components_json"], {}).get(k) or {}) for r in rows]
        ok = [s["score"] for s in sc if s.get("state") == "complete"]
        live[k] = {"scored": len(ok), "unavailable": len(sc) - len(ok), "mean": float(np.mean(ok)) if ok else None, "min": min(ok) if ok else None, "max": max(ok) if ok else None,
                   "hist": np.histogram(ok, bins=10, range=(0, 1))[0].tolist() if ok else [0] * 10, "reasons": dict(Counter(s.get("reason") for s in sc if s.get("state") != "complete"))}
    fus = [db.jload(r["fusion_json"], {}) for r in rows]
    live["fusion"] = {"scored": sum(x.get("state") == "complete" for x in fus), "unavailable": sum(x.get("state") != "complete" for x in fus),
                      "mean": float(np.mean([x["score"] for x in fus if x.get("state") == "complete"])) if any(x.get("state") == "complete" for x in fus) else None,
                      "hist": np.histogram([x["score"] for x in fus if x.get("state") == "complete"], bins=10, range=(0, 1))[0].tolist() if any(x.get("state") == "complete" for x in fus) else [0] * 10}
    closed = db.q("SELECT outcome, COUNT(*) n FROM cases WHERE status IN ('RESOLVED','FALSE_POSITIVE') GROUP BY outcome")
    surrogate = SURROGATE_DIR / "surrogate_eval.json"
    return {"research": _research(), "surrogate": json.loads(surrogate.read_text(encoding="utf-8")) if surrogate.exists() else None, "live": live, "live_transactions": len(rows),
            "analyst_outcomes": closed, "models": models_desc,
            "notes": ["Historical PaySim metrics (results/*) come from the research pipeline's held-out test split (3,000 rows, 12 fraud). They are not computed on live demo traffic.",
                      "Simulated live payments carry NO ground-truth fraud label, so precision/recall/ROC-AUC cannot be computed for them. Only score distributions and analyst case outcomes are shown.",
                      "With only 12 positive test cases the research metrics have very wide uncertainty."]}


def transaction_analytics(f=None) -> dict[str, Any]:
    rows = _txns(f)
    unit, groups = _group_time(rows)
    by_hour = Counter(datetime.fromisoformat(r["created_at"]).hour for r in rows)
    by_day = Counter(datetime.fromisoformat(r["created_at"]).strftime("%a %d %b") for r in sorted(rows, key=lambda x: x["created_at"]))
    n = len(rows)
    finished = [r for r in rows if r["outcome"]]
    return {
        "total_volume": sum(r["amount"] for r in rows), "count": n, "avg_value": (sum(r["amount"] for r in rows) / n) if n else None,
        "trend": [{"bucket": g["bucket"], "count": len(g["rows"]), "value": sum(x["amount"] for x in g["rows"])} for g in groups], "bucket_unit": unit,
        "hourly": [{"hour": f"{h:02d}:00", "count": by_hour.get(h, 0)} for h in range(24)], "daily": [{"day": k, "count": v} for k, v in by_day.items()],
        "types": [{"type": k, "count": v} for k, v in Counter(r["txn_type"] for r in rows).items()],
        "channels": [{"channel": k, "count": v} for k, v in Counter(r["channel"] for r in rows).items()],
        "approval_rate": sum(r["outcome"] == "SUCCESSFUL" for r in finished) / len(finished) if finished else None,
        "rejection_rate": sum(r["outcome"] == "DECLINED" for r in finished) / len(finished) if finished else None,
        "outcomes": [{"outcome": k, "count": v} for k, v in Counter(r["outcome"] for r in finished).items()],
        "decline_reasons": [{"reason": k or "-", "count": v} for k, v in Counter(r["reason_category"] for r in rows if r["outcome"] in ("DECLINED", "FAILED")).items()],
    }


def fraud_analytics(f=None) -> dict[str, Any]:
    rows = _txns(f)
    ids = {r["txn_id"] for r in rows}
    al = [a for a in alerts(limit=1000) if a["txn_id"] in ids]
    unit, groups = _group_time(rows)
    risk_acc: dict[str, list[float]] = defaultdict(list)
    for r in rows:
        if r["risk_score"] is not None:
            risk_acc[r["sender_id"]].append(r["risk_score"])
    names = {a["account_id"]: a["name"] for a in db.q("SELECT account_id,name FROM accounts")}
    high_acc = sorted(({"account_id": k, "name": names.get(k, k), "avg_risk": float(np.mean(v)), "max_risk": max(v), "scored": len(v),
                        "alerts": sum(a["account_id"] == k for a in al)} for k, v in risk_acc.items()), key=lambda x: -(x["alerts"] * 10 + x["max_risk"]))[:10]
    ben: dict[str, dict[str, Any]] = {}
    for r in rows:
        if r["status"] in ("ON_HOLD", "UNDER_REVIEW") or r["risk_level"] in ("HIGH", "CRITICAL") or r["decision_source"] == "ANALYST" and r["outcome"] == "DECLINED":
            b = ben.setdefault(r["receiver_id"], {"receiver": r["receiver_name"], "vpa": r["receiver_vpa"], "external": bool(r["external"]), "flagged": 0, "value": 0.0})
            b["flagged"] += 1; b["value"] += r["amount"]
    cs = db.q("SELECT outcome, status, COUNT(*) n FROM cases GROUP BY outcome, status")
    series_alerts = [{"bucket": g["bucket"], "alerts": sum(a["txn_id"] in {x["txn_id"] for x in g["rows"]} for a in al)} for g in groups]
    return {"alerts_total": len(al), "alert_trend": series_alerts, "severity": dict(Counter(a["severity"] for a in al)), "risk_levels": dict(Counter((r["risk_level"] or "UNAVAILABLE") for r in rows if r["features_json"])),
            "high_risk_accounts": high_acc, "suspicious_beneficiaries": sorted(ben.values(), key=lambda b: -b["flagged"])[:10],
            "case_outcomes": cs, "indicator_counts": dict(Counter(i["code"] for a in al for i in a["indicators"] if not i["code"].startswith("SHAP_"))),
            "account_risk_trend": [{"bucket": g["bucket"], **{names.get(s, s): float(np.mean([x["risk_score"] for x in g["rows"] if x["sender_id"] == s and x["risk_score"] is not None])) for s in {x["sender_id"] for x in g["rows"] if x["risk_score"] is not None}}} for g in groups]}


def operational_analytics(f=None, models_desc=None) -> dict[str, Any]:
    rows = _txns(f)
    pm = [r["processing_ms"] for r in rows if r["processing_ms"]]
    resolved = db.q("SELECT created_at, resolved_at FROM cases WHERE resolved_at IS NOT NULL")
    res_s = [(datetime.fromisoformat(c["resolved_at"]) - datetime.fromisoformat(c["created_at"])).total_seconds() for c in resolved]
    adapters = db.q("SELECT * FROM adapters")
    return {"avg_processing_ms": float(np.mean(pm)) if pm else None, "p95_processing_ms": float(np.percentile(pm, 95)) if pm else None, "avg_alert_resolution_s": float(np.mean(res_s)) if res_s else None,
            "resolved_cases": len(res_s), "awaiting_review": sum(r["status"] in ("UNDER_REVIEW", "ON_HOLD") for r in rows), "decision_distribution": dict(Counter(r["decision"] for r in rows if r["decision"])),
            "model_availability": {k: {"state": v["state"], "reason": v.get("reason")} for k, v in (models_desc or {}).get("models", {}).items()},
            "connectors": [{"name": a["name"], "label": a["label"], "status": a["status"] if a["enabled"] else "DISABLED", "requests": a["req_count"], "failures": a["fail_count"],
                            "avg_latency_ms": (a["total_latency_ms"] / a["req_count"]) if a["req_count"] else None} for a in adapters],
            "processing_series": [{"i": i + 1, "ms": r["processing_ms"]} for i, r in enumerate(sorted([r for r in rows if r["processing_ms"]], key=lambda r: r["created_at"]))][-60:]}


def export_csv(kind: str, f=None) -> str:
    buf = io.StringIO()
    w = csv.writer(buf)
    if kind == "transactions":
        w.writerow(["txn_id", "correlation_id", "created_at", "sender_id", "receiver_id", "receiver_vpa", "amount", "txn_type", "channel", "scenario_id", "status", "outcome", "decision", "decision_source", "reason_category",
                    "xgboost", "isolation_forest", "lstm", "hgnn", "fused_risk", "risk_level", "settlement_status", "hold_state", "processing_ms"])
        for r in _txns(f):
            s = summary(r)["scores"]
            w.writerow([r["txn_id"], r["correlation_id"], r["created_at"], r["sender_id"], r["receiver_id"], r["receiver_vpa"], r["amount"], r["txn_type"], r["channel"], r["scenario_id"], r["status"], r["outcome"], r["decision"],
                        r["decision_source"], r["reason_category"], s["xgboost"], s["isolation_forest"], s["lstm"], s["hgnn"], r["risk_score"], r["risk_level"], r["settlement_status"], r["hold_state"], r["processing_ms"]])
    elif kind == "alerts":
        w.writerow(["alert_id", "txn_id", "account_id", "risk_score", "severity", "status", "created_at", "case_id", "indicators"])
        for a in alerts(limit=5000):
            w.writerow([a["alert_id"], a["txn_id"], a["account_id"], a["risk_score"], a["severity"], a["status"], a["created_at"], a["case_id"], " | ".join(i["text"] for i in a["indicators"])])
    elif kind == "cases":
        w.writerow(["case_id", "alert_id", "txn_id", "account_id", "status", "priority", "assignee", "created_at", "resolved_at", "outcome", "resolution"])
        for c in cases():
            w.writerow([c[k] for k in ("case_id", "alert_id", "txn_id", "account_id", "status", "priority", "assignee", "created_at", "resolved_at", "outcome", "resolution")])
    elif kind == "audit":
        w.writerow(["id", "ts", "run_id", "actor", "action", "entity_type", "entity_id", "status", "correlation_id", "detail"])
        for a in db.q("SELECT * FROM audit ORDER BY id"):
            w.writerow([a["id"], a["ts"], a["run_id"], a["actor"], a["action"], a["entity_type"], a["entity_id"], a["status"], a["correlation_id"], a["detail_json"]])
    else:
        raise ValueError("unknown export kind")
    return buf.getvalue()


def federated() -> dict[str, Any]:
    rounds = pd.read_csv(RESULTS / "federated_rounds.csv").to_dict("records") if (RESULTS / "federated_rounds.csv").exists() else []
    for r in rounds:
        for k in ("client_sizes", "client_training_seconds"):
            if isinstance(r.get(k), str):
                r[k] = json.loads(r[k])
    vs = pd.read_csv(RESULTS / "federated_vs_centralized.csv").replace({np.nan: None}).to_dict("records") if (RESULTS / "federated_vs_centralized.csv").exists() else []
    cfg = {}
    if (RESULTS / "experiment_config.txt").exists():
        cfg = dict(line.split("=", 1) for line in (RESULTS / "experiment_config.txt").read_text().splitlines() if "=" in line)
    return {"rounds": rounds, "comparison": vs, "config": cfg, "simulation_disclaimer": "Single-machine simulation of the FedAvg protocol on PaySim partitions with 3 non-IID (Dirichlet α=0.3) synthetic clients. Not real institutions; no privacy guarantee."}
