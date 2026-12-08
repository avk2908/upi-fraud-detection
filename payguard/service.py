"""Payment lifecycle orchestrator + analyst/case workflows (the single shared backend state)."""
from __future__ import annotations

import asyncio
import hashlib
import time
from datetime import datetime, timezone
from typing import Any

from payguard import db, ledger, policy
from payguard.adapters import AdapterError, StageHook, build_registry
from payguard.events import HUB, RUNTIME
from payguard.features import engineer
from payguard.ml import LABEL, ModelService
from payguard.seed import ANALYSTS, hash_pin

STAGES = [("initiated", "Payment initiated"), ("validation", "Transaction validation"), ("features", "Feature engineering"),
          ("xgboost", "XGBoost analysis"), ("isolation_forest", "Isolation Forest analysis"), ("lstm", "LSTM sequence analysis"),
          ("hgnn", "HGNN relational analysis"), ("fusion", "Risk fusion"), ("policy", "Policy decision"), ("execution", "Payment execution / hold")]
STAGE_LABEL = dict(STAGES)
CHANNEL_TYPE = {"P2P": "TRANSFER", "MERCHANT": "PAYMENT", "BANK_TRANSFER": "TRANSFER"}
OUTCOME = {"APPROVE": "SUCCESSFUL", "REQUIRE_REVIEW": "UNDER_REVIEW", "HOLD": "ON_HOLD", "DECLINE": "DECLINED", "FAILED": "FAILED"}
STATUS = {"APPROVE": "SETTLED", "REQUIRE_REVIEW": "UNDER_REVIEW", "HOLD": "ON_HOLD", "DECLINE": "DECLINED", "FAILED": "FAILED"}
PRIORITY = {"CRITICAL": "P1", "HIGH": "P2", "MEDIUM": "P3", "LOW": "P4"}
PENDING = ("UNDER_REVIEW", "ON_HOLD")


class PaymentError(Exception):
    def __init__(self, status: int, message: str):
        super().__init__(message)
        self.status, self.message = status, message


def summary(t: dict[str, Any]) -> dict[str, Any]:
    comps = db.jload(t.get("components_json"), {}) or {}
    fus = db.jload(t.get("fusion_json"), {}) or {}
    return {
        "txn_id": t["txn_id"], "correlation_id": t["correlation_id"], "run_id": t.get("run_id"), "sender_id": t["sender_id"], "sender_name": t.get("sender_name"),
        "receiver_id": t["receiver_id"], "receiver_name": t.get("receiver_name"), "receiver_vpa": t.get("receiver_vpa"), "external": bool(t.get("external")),
        "amount": t["amount"], "created_at": t["created_at"], "txn_type": t.get("txn_type"), "channel": t.get("channel"), "scenario_id": t.get("scenario_id"),
        "source": t.get("source"), "status": t["status"], "outcome": t.get("outcome"), "decision": t.get("decision"), "decision_source": t.get("decision_source"),
        "reason_category": t.get("reason_category"), "risk_score": t.get("risk_score"), "risk_level": t.get("risk_level"), "settlement_status": t.get("settlement_status"),
        "hold_state": t.get("hold_state"), "processing_ms": t.get("processing_ms"),
        "scores": {k: (comps.get(k) or {}).get("score") for k in ("xgboost", "isolation_forest", "lstm", "hgnn")},
        "component_states": {k: (comps.get(k) or {}).get("state") for k in ("xgboost", "isolation_forest", "lstm", "hgnn")},
        "fusion_state": fus.get("state"),
    }


def load_txn(txn_id: str, conn=None) -> dict[str, Any] | None:
    sql = ("SELECT t.*, s.name AS sender_name FROM transactions t LEFT JOIN accounts s ON s.account_id=t.sender_id WHERE t.txn_id=?")
    if conn is not None:
        r = conn.execute(sql, (txn_id,)).fetchone()
        return dict(r) if r else None
    return db.q1(sql, (txn_id,))


class Platform:
    def __init__(self) -> None:
        self.models = ModelService()
        self.adapters = build_registry(self.models)
        self.locks: dict[str, asyncio.Lock] = {}
        self.tasks: set[asyncio.Task] = set()
        self.pin_failures: dict[str, list[float]] = {}

    def lock(self, key: str) -> asyncio.Lock:
        return self.locks.setdefault(key, asyncio.Lock())

    async def audit(self, action: str, **kw) -> dict[str, Any]:
        row = db.audit(None, action, **kw)
        await HUB.emit("audit", row)
        return row

    # ------------------------------------------------------------------ authentication
    async def verify_pin(self, account_id: str, pin: str) -> dict[str, Any]:
        acct = db.q1("SELECT * FROM accounts WHERE account_id=? AND kind='customer'", (account_id,))
        if not acct:
            raise PaymentError(404, "Account not found")
        recent = [t for t in self.pin_failures.get(account_id, []) if time.time() - t < 30]
        if len(recent) >= 5:
            raise PaymentError(429, "Too many incorrect PIN attempts. Try again in 30 seconds (simulated lockout).")
        if hash_pin(pin) != acct["pin"]:
            self.pin_failures[account_id] = recent + [time.time()]
            await self.audit("AUTHENTICATION_FAILED", actor=account_id, entity_type="account", entity_id=account_id, status="DENIED", detail={"attempts": len(recent) + 1})
            raise PaymentError(401, f"Incorrect UPI PIN. {4 - len(recent)} attempts remaining.")
        self.pin_failures.pop(account_id, None)
        auth_id = db.new_id("AUTH")
        with db.tx() as c:
            c.execute("INSERT INTO auth_sessions(auth_id,account_id,ts,expires_at) VALUES (?,?,?,?)", (auth_id, account_id, db.utcnow(), time.time() + 600))
        await self.audit("AUTHENTICATION_COMPLETED", actor=account_id, entity_type="account", entity_id=account_id, detail={"auth_id": auth_id, "method": "UPI PIN (simulated)"})
        return {"auth_id": auth_id, "expires_in_s": 600}

    def check_auth(self, auth_id: str | None, account_id: str) -> None:
        r = db.q1("SELECT * FROM auth_sessions WHERE auth_id=?", (auth_id or "",))
        if not r or r["account_id"] != account_id or r["expires_at"] < time.time():
            raise PaymentError(401, "Authentication required: please confirm with your UPI PIN")

    # ------------------------------------------------------------------ ingress + idempotency
    async def submit_payment(self, req: dict[str, Any]) -> dict[str, Any]:
        self.check_auth(req.get("auth_id"), req["sender_id"])
        amount = round(float(req["amount"]), 2)
        if amount <= 0:
            raise PaymentError(422, "Amount must be greater than zero")
        key = (req.get("idempotency_key") or "").strip() or db.new_id("IDEM")
        channel = req.get("channel") or "P2P"
        if channel not in CHANNEL_TYPE:
            raise PaymentError(422, f"Unknown channel {channel}")
        vpa = req["receiver_vpa"].strip()
        body = f"{req['sender_id']}|{vpa.lower()}|{amount}|{channel}|{req.get('note') or ''}"
        request_hash = hashlib.sha256(body.encode()).hexdigest()
        corr, txn_id = db.new_id("COR"), db.new_id("TXN")
        duplicate = None
        with db.tx() as c:
            idem_key = f"{req['sender_id']}:{key}"
            ex = c.execute("SELECT * FROM idempotency WHERE idem_key=?", (idem_key,)).fetchone()
            if ex:
                if ex["request_hash"] != request_hash:
                    db.audit(c, "IDEMPOTENCY_CONFLICT", actor=req["sender_id"], entity_type="transaction", entity_id=ex["txn_id"], status="REJECTED", correlation_id=corr, detail={"key": key})
                    raise PaymentError(409, "Idempotency key was already used with a different payment request")
                duplicate = ex["txn_id"]
                row = db.audit(c, "DUPLICATE_PAYMENT_BLOCKED", actor=req["sender_id"], entity_type="transaction", entity_id=duplicate, status="BLOCKED", correlation_id=corr,
                               detail={"idempotency_key": key, "message": "Same idempotency key and payload: original result returned, no second payment processed"})
            else:
                sender = c.execute("SELECT * FROM accounts WHERE account_id=? AND kind='customer'", (req["sender_id"],)).fetchone()
                if not sender:
                    raise PaymentError(404, "Sender account not found")
                rcv = c.execute("SELECT * FROM accounts WHERE lower(upi_id)=lower(?)", (vpa,)).fetchone()
                rid = rcv["account_id"] if rcv else "EXT:" + vpa.lower()
                epoch = datetime.fromisoformat(db.get_meta("epoch", c))
                now = datetime.now(timezone.utc)
                c.execute(
                    "INSERT INTO transactions(txn_id,correlation_id,run_id,idempotency_key,sender_id,receiver_id,receiver_vpa,receiver_name,external,amount,note,txn_type,channel,scenario_id,source,created_at,step,status,auth_id) "
                    "VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                    (txn_id, corr, db.get_meta("run_id", c), key, req["sender_id"], rid, vpa, rcv["name"] if rcv else req.get("receiver_name") or "Unregistered UPI ID", 0 if rcv else 1,
                     amount, req.get("note"), CHANNEL_TYPE[channel], channel, req.get("scenario_id"), req.get("source") or "customer",
                     now.isoformat(timespec="milliseconds"), (now - epoch).total_seconds() / 3600, "INITIATED", req.get("auth_id")))
                c.execute("INSERT INTO idempotency VALUES (?,?,?,?)", (idem_key, request_hash, txn_id, db.utcnow()))
                row = db.audit(c, "PAYMENT_INITIATED", actor=req["sender_id"], entity_type="transaction", entity_id=txn_id, correlation_id=corr,
                               detail={"amount": amount, "to": vpa, "channel": channel, "idempotency_key": key, "scenario": req.get("scenario_id")})
        await HUB.emit("audit", row)
        if duplicate:
            t = load_txn(duplicate)
            await HUB.emit("duplicate", {"txn_id": duplicate, "idempotency_key": key})
            return {"txn": summary(t), "duplicate": True, "message": "Duplicate request detected - the original payment was returned and nothing was processed twice."}
        t = load_txn(txn_id)
        await HUB.emit("txn_created", summary(t))
        task = asyncio.create_task(self._process_guarded(txn_id))
        self.tasks.add(task)
        task.add_done_callback(self.tasks.discard)
        return {"txn": summary(t), "duplicate": False, "task": task}

    async def wait(self, txn_id: str, timeout: float = 90) -> dict[str, Any]:
        end = time.time() + timeout
        while time.time() < end:
            t = load_txn(txn_id)
            if t and t["outcome"]:
                return t
            await asyncio.sleep(0.15)
        raise PaymentError(504, "timed out waiting for payment")

    # ------------------------------------------------------------------ processing
    async def _process_guarded(self, txn_id: str) -> None:
        t = load_txn(txn_id)
        async with self.lock(t["sender_id"]):
            started = time.perf_counter()
            ctx = {"txn": t, "corr": t["correlation_id"], "stages": {}, "started": started}
            try:
                await self._run(ctx)
            except Exception as exc:  # noqa: BLE001  -- any unexpected fault = technical failure, no money moves
                await self._finish_no_money(ctx, "FAILED", "TECHNICAL_FAILURE", f"Unexpected processing error: {type(exc).__name__}: {exc}", "SYSTEM")

    async def _stage(self, ctx, key: str, status: str, **extra) -> None:
        st = ctx["stages"].setdefault(key, {"key": key, "label": STAGE_LABEL.get(key, key)})
        st.update({"status": status, "ts": db.utcnow(), **extra})
        with db.tx() as c:
            c.execute("UPDATE transactions SET stages_json=? WHERE txn_id=?", (db.jdump(ctx["stages"]), ctx["txn"]["txn_id"]))
        await HUB.emit("stage", {"txn_id": ctx["txn"]["txn_id"], "stage": st})

    async def _skip_rest(self, ctx, from_key: str, reason: str) -> None:
        seen = False
        for key, _ in STAGES:
            if key == from_key:
                seen = True
            if seen and key not in ctx["stages"]:
                await self._stage(ctx, key, "skipped", detail=reason)

    async def _run(self, ctx) -> None:
        t, corr = ctx["txn"], ctx["corr"]
        A = self.adapters
        await self._stage(ctx, "initiated", "complete", detail="Request accepted; idempotency key recorded")
        # ---- 4/5/6: gateway validation, account checks, balance --------------------------------
        await self._stage(ctx, "validation", "running")
        t0 = time.perf_counter()
        sender = None
        try:
            sender = await A["core_banking"].get_account(t["sender_id"], corr)
            gw = await A["upi_gateway"].validate({"txn_id": t["txn_id"], "amount": t["amount"], "receiver_vpa": t["receiver_vpa"], "sender_vpa": sender["upi_id"]}, corr)
            if not gw["ok"]:
                return await self._decline_validation(ctx, "INVALID_REQUEST", gw["message"], t0)
            ben = await A["core_banking"].resolve_beneficiary(t["receiver_vpa"], corr)
            if not ben["found"]:
                return await self._decline_validation(ctx, "INVALID_BENEFICIARY", "Recipient UPI ID was not found", t0)
            kyc = {"status": "UNAVAILABLE"}
            try:
                kyc = await A["kyc"].verify(t["sender_id"], corr)
            except AdapterError:
                pass  # explicit: policy rule treats non-VERIFIED (incl. UNAVAILABLE) as review
        except AdapterError as exc:
            return await self._finish_no_money(ctx, "FAILED", "TECHNICAL_FAILURE", f"Payment infrastructure unavailable: {exc}", "ADAPTER", stage="validation", t0=t0)
        ctx["kyc"] = kyc["status"]
        sender = db.q1("SELECT * FROM accounts WHERE account_id=?", (t["sender_id"],))
        if sender["payments_paused"]:
            return await self._decline_validation(ctx, "ACCOUNT_RESTRICTED", "Payments are paused on your account (security setting)", t0)
        available = sender["balance"] - sender["held"]
        if t["amount"] > available + 1e-9:
            return await self._decline_validation(ctx, "INSUFFICIENT_FUNDS",
                                                  f"Insufficient available balance (₹{available:,.2f} available). This is an account-validation decline, not a fraud decision.", t0)
        await self._stage(ctx, "validation", "complete", ms=(time.perf_counter() - t0) * 1000,
                          detail=f"Gateway OK · beneficiary {'internal' if ben['internal'] else 'external (unregistered)'} · KYC {ctx['kyc']} · balance sufficient · idempotent")
        # ---- 8: feature engineering -----------------------------------------------------------
        await self._dwell()
        await self._stage(ctx, "features", "running")
        f0 = time.perf_counter()
        rcv = ben["account"]
        old_dest = float(rcv["balance"]) if rcv else 0.0
        pol = policy.get_policy()
        with db.read() as c:
            feats, signals, seq = engineer(c, txn_id=t["txn_id"], created_at=t["created_at"], sender_id=t["sender_id"], receiver_id=t["receiver_id"], amount=t["amount"],
                                           step=t["step"], ptype=t["txn_type"], old_org=sender["balance"], new_org=sender["balance"] - t["amount"],
                                           old_dest=old_dest, new_dest=(old_dest + t["amount"]) if rcv else 0.0,
                                           velocity_window_min=pol["rules"]["velocity"]["window_minutes"])
            ev = c.execute("SELECT features_json, sender_id, receiver_id FROM transactions WHERE features_json IS NOT NULL AND txn_id!=? AND created_at<=? ORDER BY created_at DESC LIMIT 1500",
                           (t["txn_id"], t["created_at"])).fetchall()
        graph_events = [{"features": db.jload(r["features_json"]), "nameOrig": r["sender_id"], "nameDest": r["receiver_id"]} for r in reversed(ev)]
        graph_events.append({"features": feats, "nameOrig": t["sender_id"], "nameDest": t["receiver_id"]})
        with db.tx() as c:
            c.execute("UPDATE transactions SET features_json=?, signals_json=?, status='SCORING' WHERE txn_id=?", (db.jdump(feats), db.jdump(signals), t["txn_id"]))
        note = "" if rcv else " · destination balance unobservable (external) → 0"
        await self._stage(ctx, "features", "complete", ms=(time.perf_counter() - f0) * 1000, detail=f"18 behavioural features · {signals['prior_transactions']} prior sender events{note}", features=feats, signals=signals)
        # ---- 9/10: model inference + fusion ---------------------------------------------------
        hook = _Hook(self, ctx)
        try:
            assess = await A["fraud_detection"].assess({"txn_id": t["txn_id"], "features": feats, "sequence": seq, "graph_events": graph_events}, hook, corr)
        except AdapterError as exc:
            reason = f"Fraud detection adapter unavailable: {exc}"
            comps = {k: {"state": "unavailable", "score": None, "reason": reason, "latency_ms": 0.0} for k in LABEL}
            fusion = self.models.fuse(comps)
            assess = {"components": comps, "fusion": fusion, "shap": {"state": "unavailable", "reason": reason, "items": []}}
            for k in LABEL:
                await self._stage(ctx, k, "unavailable", detail=reason)
            await self._stage(ctx, "fusion", "unavailable", detail=fusion["reason"])
            await self.audit("MODEL_INFERENCE_FAILED", actor="fraud_detection", entity_type="transaction", entity_id=t["txn_id"], status="ERROR", correlation_id=corr, detail={"reason": reason})
        comps, fusion, shap = assess["components"], assess["fusion"], assess["shap"]
        for k, v in comps.items():
            await self.audit("MODEL_INFERENCE_COMPLETED" if v["state"] == "complete" else "MODEL_INFERENCE_FAILED", actor=f"model:{k}", entity_type="transaction", entity_id=t["txn_id"],
                             status="OK" if v["state"] == "complete" else "UNAVAILABLE", correlation_id=corr, detail={"score": v["score"], "reason": v.get("reason"), "latency_ms": round(v.get("latency_ms", 0), 2)})
        await self.audit("RISK_ASSESSMENT_GENERATED", actor="risk_engine", entity_type="transaction", entity_id=t["txn_id"], status="OK" if fusion["state"] == "complete" else "UNAVAILABLE",
                         correlation_id=corr, detail={"fused": fusion["score"], "level": fusion["level"], "reason": fusion["reason"]})
        # ---- 11: policy -----------------------------------------------------------------------
        await self._dwell()
        await self._stage(ctx, "policy", "running")
        p0 = time.perf_counter()
        pol = policy.get_policy()
        sender = db.q1("SELECT * FROM accounts WHERE account_id=?", (t["sender_id"],))
        decision = policy.evaluate(pol, amount=t["amount"], sender=sender, signals=signals, fusion=fusion, shap=shap, kyc_status=ctx["kyc"], available_balance=sender["balance"] - sender["held"])
        message = policy.customer_message(decision["decision"], decision["reason_category"], decision["customer_codes"])
        risk = fusion["score"]
        with db.tx() as c:
            c.execute("UPDATE transactions SET components_json=?, fusion_json=?, shap_json=?, risk_score=?, risk_level=?, policy_json=? WHERE txn_id=?",
                      (db.jdump(comps), db.jdump(fusion), db.jdump(shap), risk, fusion["level"], db.jdump(decision), t["txn_id"]))
        await self._stage(ctx, "policy", "complete", ms=(time.perf_counter() - p0) * 1000, decision=decision["decision"], detail=f"{decision['decision']} · source {decision['decision_source']}"
                          + (f" · rules {', '.join(decision['rule_hits'])}" if decision["rule_hits"] else ""))
        await self.audit({"APPROVE": "PAYMENT_APPROVED", "DECLINE": "PAYMENT_DECLINED", "REQUIRE_REVIEW": "PAYMENT_SENT_FOR_REVIEW", "HOLD": "TRANSACTION_PLACED_ON_HOLD"}[decision["decision"]],
                         actor="policy_engine", entity_type="transaction", entity_id=t["txn_id"], correlation_id=corr,
                         detail={"decision": decision["decision"], "source": decision["decision_source"], "reasons": [r["text"] for r in decision["reasons"]]})
        # ---- 12-14: execution -----------------------------------------------------------------
        await self._dwell()
        await self._stage(ctx, "execution", "running")
        e0 = time.perf_counter()
        base_fields = {"decision": decision["decision"], "decision_source": decision["decision_source"], "reason_category": decision["reason_category"],
                       "customer_message": message, "reasons_json": db.jdump(decision["reasons"]), "policy_json": db.jdump(decision),
                       "processing_ms": (time.perf_counter() - ctx["started"]) * 1000}
        txn = load_txn(t["txn_id"])
        try:
            if decision["decision"] == "APPROVE":
                await A["upi_gateway"].authorise(txn, corr)
                res = await A["core_banking"].settle(txn, {**base_fields, "status": "SETTLED", "outcome": "SUCCESSFUL", "authorised": 1, "stages_json": db.jdump(ctx["stages"])}, corr, from_hold=False)
                detail = "Authorised and settled; balances updated atomically"
            elif decision["decision"] in ("REQUIRE_REVIEW", "HOLD"):
                res = await A["core_banking"].hold(txn, {**base_fields, "status": STATUS[decision["decision"]], "outcome": OUTCOME[decision["decision"]], "authorised": 1}, corr)
                detail = "Funds reserved (authorisation hold); NOT settled"
            else:
                with db.tx() as c:
                    ledger.finalize_no_money(c, t["txn_id"], {**base_fields, "status": "DECLINED", "outcome": "DECLINED"})
                res, detail = {}, "Declined - no funds moved"
        except ledger.InsufficientFunds:
            return await self._decline_validation(ctx, "INSUFFICIENT_FUNDS", "Available balance changed while processing (concurrent payment)", e0)
        except AdapterError as exc:
            return await self._finish_no_money(ctx, "FAILED", "TECHNICAL_FAILURE", f"Settlement infrastructure failed: {exc}", "ADAPTER", stage="execution", t0=e0)
        for row in res.get("audit_rows", []):
            await HUB.emit("audit", row)
        await self._stage(ctx, "execution", "complete", ms=(time.perf_counter() - e0) * 1000, detail=detail)
        await self._after_decision(ctx, decision, fusion)

    async def _dwell(self) -> None:
        if RUNTIME.stage_dwell_ms > 0:
            await asyncio.sleep(RUNTIME.stage_dwell_ms / 1000 / max(RUNTIME.speed, 0.1))

    async def _decline_validation(self, ctx, category: str, text: str, t0: float) -> None:
        await self._stage(ctx, "validation", "failed", ms=(time.perf_counter() - t0) * 1000, detail=text)
        await self._finish_no_money(ctx, "DECLINE", category, text, "VALIDATION", already_staged=True)

    async def _finish_no_money(self, ctx, decision: str, category: str, text: str, source: str, stage: str | None = None, t0: float | None = None, already_staged: bool = False) -> None:
        t = ctx["txn"]
        if stage and not already_staged:
            await self._stage(ctx, stage, "failed", ms=(time.perf_counter() - t0) * 1000 if t0 else None, detail=text)
        await self._skip_rest(ctx, "features" if "features" not in ctx["stages"] else "policy", f"Not run: {text}")
        msg = {"INSUFFICIENT_FUNDS": f"Insufficient balance. {text.split('.')[0]}. No money was moved.",
               "TECHNICAL_FAILURE": "We couldn't complete this payment due to a technical problem. No money was moved - please try again.",
               "INVALID_BENEFICIARY": "We couldn't find that UPI ID. No money was moved.", "ACCOUNT_RESTRICTED": text + ". No money was moved."}.get(category, text + " No money was moved.")
        fields = {"decision": "FAILED" if decision == "FAILED" else "DECLINE", "decision_source": source, "reason_category": category, "customer_message": msg,
                  "status": "FAILED" if decision == "FAILED" else "DECLINED", "outcome": "FAILED" if decision == "FAILED" else "DECLINED",
                  "reasons_json": db.jdump([{"code": category, "source": source, "text": text}]), "processing_ms": (time.perf_counter() - ctx["started"]) * 1000,
                  "stages_json": db.jdump(ctx["stages"])}
        with db.tx() as c:
            ledger.finalize_no_money(c, t["txn_id"], fields)
        await self.audit("PAYMENT_FAILED" if decision == "FAILED" else "PAYMENT_DECLINED", actor=source.lower(), entity_type="transaction", entity_id=t["txn_id"], status="ERROR" if decision == "FAILED" else "DECLINED",
                         correlation_id=ctx["corr"], detail={"category": category, "reason": text, "balances_changed": False})
        await self._notify(ctx, "Payment failed" if decision == "FAILED" else "Payment declined", msg, "PAYMENT")
        await HUB.emit("txn_update", summary(load_txn(t["txn_id"])))

    async def _after_decision(self, ctx, decision, fusion) -> None:
        t, corr = ctx["txn"], ctx["corr"]
        alert = None
        if decision["alert_required"]:
            alert = await self._create_alert(t["txn_id"], t["sender_id"], fusion["score"], decision, corr, source="POLICY")
        txn = load_txn(t["txn_id"])
        title = {"APPROVE": "Payment successful", "REQUIRE_REVIEW": "Payment under review", "HOLD": "Payment on hold", "DECLINE": "Payment declined"}[decision["decision"]]
        await self._notify(ctx, title, f"₹{t['amount']:,.2f} to {t['receiver_name']}: {txn['customer_message']}", "PAYMENT")
        await HUB.emit("txn_update", summary(load_txn(t["txn_id"])))
        if alert:
            await HUB.emit("alert", alert)

    async def _notify(self, ctx, title, body, kind) -> None:
        t = ctx["txn"]
        try:
            await self.adapters["notification"].send(t["sender_id"], title, body, t["txn_id"], kind, ctx["corr"])
            await self.audit("NOTIFICATION_SENT", actor="notification", entity_type="transaction", entity_id=t["txn_id"], correlation_id=ctx["corr"], detail={"title": title, "simulated": True})
        except AdapterError as exc:
            await self.audit("NOTIFICATION_SKIPPED", actor="notification", entity_type="transaction", entity_id=t["txn_id"], status="ERROR", correlation_id=ctx["corr"], detail={"reason": str(exc)})

    async def _create_alert(self, txn_id: str, account_id: str, risk, decision, corr: str, source: str) -> dict[str, Any]:
        alert_id = db.new_id("ALR")
        with db.tx() as c:
            c.execute("INSERT INTO alerts(alert_id,txn_id,account_id,risk_score,severity,indicators_json,status,created_at,source,run_id) VALUES (?,?,?,?,?,?,?,?,?,?)",
                      (alert_id, txn_id, account_id, risk, decision["severity"], db.jdump(decision["indicators"]), "OPEN", db.utcnow(), source, db.get_meta("run_id", c)))
            row = db.audit(c, "ALERT_GENERATED", actor="alerting", entity_type="alert", entity_id=alert_id, correlation_id=corr, detail={"txn_id": txn_id, "severity": decision["severity"], "indicators": [i["text"] for i in decision["indicators"]]})
        await HUB.emit("audit", row)
        alert = db.q1("SELECT * FROM alerts WHERE alert_id=?", (alert_id,))
        if decision["severity"] in ("CRITICAL", "HIGH"):
            try:
                case = await self.adapters["case_management"].open_case(alert, PRIORITY[decision["severity"]], corr)
                await self.audit("CASE_OPENED", actor="case_management", entity_type="case", entity_id=case["case_id"], correlation_id=corr, detail={"alert_id": alert_id, "auto": True})
                await HUB.emit("case", {"case_id": case["case_id"], "alert_id": alert_id})
                alert = db.q1("SELECT * FROM alerts WHERE alert_id=?", (alert_id,))
            except AdapterError as exc:
                await self.audit("CASE_OPEN_FAILED", actor="case_management", entity_type="alert", entity_id=alert_id, status="ERROR", correlation_id=corr, detail={"reason": str(exc)})
        return alert

    # ------------------------------------------------------------------ analyst actions
    def _analyst(self, name: str) -> dict[str, str]:
        a = next((x for x in ANALYSTS if x["name"] == name or x["id"] == name), None)
        if not a:
            raise PaymentError(403, "Not an authorised demo analyst")
        return a

    async def analyst_action(self, txn_id: str, action: str, analyst_name: str, reason: str) -> dict[str, Any]:
        analyst = self._analyst(analyst_name)
        reason = (reason or "").strip()
        if action in ("approve", "release", "reject") and len(reason) < 3:
            raise PaymentError(422, "A reason is required for this action")
        t = load_txn(txn_id)
        if not t:
            raise PaymentError(404, "Transaction not found")
        corr = t["correlation_id"]
        async with self.lock(t["sender_id"]):
            t = load_txn(txn_id)
            if action in ("approve", "release", "reject", "review", "escalate") and t["status"] not in PENDING:
                raise PaymentError(409, f"Transaction is {t['status']}; only transactions under review or on hold can be actioned")
            if action == "approve" and t["status"] != "UNDER_REVIEW":
                raise PaymentError(409, "Use 'release' for transactions on hold")
            if action == "release" and t["status"] != "ON_HOLD":
                raise PaymentError(409, "Use 'approve' for transactions under review")
            before = t["status"]
            if action in ("approve", "release"):
                msg = "Your payment was reviewed and completed successfully."
                f = {"status": "SETTLED", "outcome": "SUCCESSFUL", "decision": "APPROVE", "decision_source": "ANALYST", "customer_message": msg}
                try:
                    res = await self.adapters["core_banking"].settle(t, f, corr, from_hold=True)
                except ledger.BusinessError as exc:
                    raise PaymentError(409, f"Settlement refused: {exc}")
                except AdapterError as exc:
                    raise PaymentError(503, f"Core banking unavailable: {exc}")
                for r in res.get("audit_rows", []): await HUB.emit("audit", r)
                to_state, title = "SETTLED", "Payment successful"
            elif action == "reject":
                msg = "After review, this payment was declined to protect your account. No money was moved."
                f = {"status": "DECLINED", "outcome": "DECLINED", "decision": "DECLINE", "decision_source": "ANALYST", "reason_category": "ANALYST_REJECTED", "customer_message": msg}
                try:
                    res = await self.adapters["core_banking"].release(t, f, corr)
                except ledger.BusinessError as exc:
                    raise PaymentError(409, f"Release refused: {exc}")
                except AdapterError as exc:
                    raise PaymentError(503, f"Core banking unavailable: {exc}")
                for r in res.get("audit_rows", []): await HUB.emit("audit", r)
                to_state, title = "DECLINED", "Payment declined"
            elif action in ("review", "escalate"):
                to_state, title, msg = before, None, None
            else:
                raise PaymentError(422, f"Unknown action {action}")
            with db.tx() as c:
                c.execute("INSERT INTO decisions(txn_id,ts,actor,action,reason,from_state,to_state) VALUES (?,?,?,?,?,?,?)", (txn_id, db.utcnow(), analyst["name"], action.upper(), reason, before, to_state))
            await self.audit("ANALYST_ACTION", actor=analyst["name"], entity_type="transaction", entity_id=txn_id, correlation_id=corr, detail={"action": action, "reason": reason, "from": before, "to": to_state})
            case = db.q1("SELECT * FROM cases WHERE txn_id=? ORDER BY created_at DESC LIMIT 1", (txn_id,))
            if action == "escalate":
                case = await self._ensure_case(txn_id, analyst, corr)
                await self.case_action(case["case_id"], "escalate", analyst["name"], {"note": reason or "Escalated from transaction review"}, _from_txn=True)
            elif action == "review":
                case = await self._ensure_case(txn_id, analyst, corr)
                await self.case_action(case["case_id"], "investigate", analyst["name"], {"note": reason or "Review started"}, _from_txn=True)
            if title:
                await self._notify({"txn": t, "corr": corr}, title, msg, "PAYMENT")
        out = load_txn(txn_id)
        await HUB.emit("txn_update", summary(out))
        return summary(out)

    async def _ensure_case(self, txn_id: str, analyst, corr: str) -> dict[str, Any]:
        case = db.q1("SELECT * FROM cases WHERE txn_id=? ORDER BY created_at DESC LIMIT 1", (txn_id,))
        if case:
            return case
        alert = db.q1("SELECT * FROM alerts WHERE txn_id=? ORDER BY created_at DESC LIMIT 1", (txn_id,))
        if not alert:
            t = load_txn(txn_id)
            pol = db.jload(t["policy_json"], {})
            alert = await self._create_alert(txn_id, t["sender_id"], t["risk_score"], {"severity": pol.get("severity") or "MEDIUM", "indicators": pol.get("indicators", [])}, corr, "ANALYST")
        res = await self.adapters["case_management"].open_case(alert, PRIORITY.get(alert["severity"], "P3"), corr)
        await self.audit("CASE_OPENED", actor=analyst["name"], entity_type="case", entity_id=res["case_id"], correlation_id=corr, detail={"alert_id": alert["alert_id"], "auto": False})
        await HUB.emit("case", {"case_id": res["case_id"], "alert_id": alert["alert_id"]})
        return db.q1("SELECT * FROM cases WHERE case_id=?", (res["case_id"],))

    async def open_case_for_alert(self, alert_id: str, analyst_name: str) -> dict[str, Any]:
        analyst = self._analyst(analyst_name)
        alert = db.q1("SELECT * FROM alerts WHERE alert_id=?", (alert_id,))
        if not alert:
            raise PaymentError(404, "Alert not found")
        if alert["case_id"]:
            raise PaymentError(409, f"Alert already has case {alert['case_id']}")
        t = load_txn(alert["txn_id"])
        case = await self._ensure_case(alert["txn_id"], analyst, t["correlation_id"])
        await HUB.emit("case", {"case_id": case["case_id"], "alert_id": alert_id})
        return case

    # ------------------------------------------------------------------ case management
    async def case_action(self, case_id: str, action: str, analyst_name: str, payload: dict[str, Any], _from_txn: bool = False) -> dict[str, Any]:
        analyst = self._analyst(analyst_name)
        case = db.q1("SELECT * FROM cases WHERE case_id=?", (case_id,))
        if not case:
            raise PaymentError(404, "Case not found")
        if case["status"] in ("RESOLVED", "FALSE_POSITIVE") and action != "note":
            raise PaymentError(409, f"Case is already {case['status']}")
        now = db.utcnow()
        note = (payload.get("note") or "").strip()
        upd: dict[str, Any] = {}
        alert_status = None
        detail = note
        if action == "assign":
            assignee = self._analyst(payload.get("assignee") or "")["name"]
            upd["assignee"] = assignee; detail = f"Assigned to {assignee}" + (f" - {note}" if note else "")
        elif action == "note":
            if not note: raise PaymentError(422, "Note text required")
        elif action == "priority":
            if payload.get("priority") not in ("P1", "P2", "P3", "P4"): raise PaymentError(422, "Invalid priority")
            upd["priority"] = payload["priority"]; detail = f"Priority {case['priority']} → {payload['priority']}" + (f" - {note}" if note else "")
        elif action == "escalate":
            upd["status"] = "ESCALATED"; alert_status = "ESCALATED"
            upd["priority"] = "P1" if case["priority"] != "P1" else "P1"; detail = f"Escalated (priority raised to P1)" + (f" - {note}" if note else "")
        elif action == "investigate":
            upd["status"] = "UNDER_INVESTIGATION"; alert_status = "INVESTIGATING"; detail = "Marked under investigation" + (f" - {note}" if note else "")
            if not case["assignee"]: upd["assignee"] = analyst["name"]
        elif action in ("resolve", "false_positive"):
            if len(note) < 3: raise PaymentError(422, "Resolution note required")
            txn_action = payload.get("txn_action") or ("approve" if action == "false_positive" else "none")
            t = load_txn(case["txn_id"])
            if t and t["status"] in PENDING and txn_action in ("approve", "reject"):
                a = ("release" if t["status"] == "ON_HOLD" else "approve") if txn_action == "approve" else "reject"
                await self.analyst_action(case["txn_id"], a, analyst["name"], f"Case {case_id} {action.replace('_', ' ')}: {note}")
            upd.update({"status": "RESOLVED" if action == "resolve" else "FALSE_POSITIVE", "resolved_at": now, "outcome": "CONFIRMED_SUSPICIOUS" if (action == "resolve" and txn_action == "reject") else
                        ("FALSE_POSITIVE" if action == "false_positive" else "RESOLVED"), "resolution": note})
            alert_status = "FALSE_POSITIVE" if action == "false_positive" else "RESOLVED"
            detail = f"{'Marked false positive' if action == 'false_positive' else 'Resolved'} (transaction action: {txn_action}) - {note}"
        else:
            raise PaymentError(422, f"Unknown case action {action}")
        with db.tx() as c:
            if upd:
                sets = ", ".join(f"{k}=?" for k in upd)
                c.execute(f"UPDATE cases SET {sets}, updated_at=? WHERE case_id=?", [*upd.values(), now, case_id])
            if alert_status and case["alert_id"]:
                c.execute("UPDATE alerts SET status=? WHERE alert_id=?", (alert_status, case["alert_id"]))
            c.execute("INSERT INTO case_events(case_id,ts,actor,action,detail) VALUES (?,?,?,?,?)", (case_id, now, analyst["name"], action.upper(), detail))
            row = db.audit(c, "CASE_ASSIGNED" if action == "assign" else "CASE_ACTION", actor=analyst["name"], entity_type="case", entity_id=case_id, correlation_id=(load_txn(case["txn_id"]) or {}).get("correlation_id"),
                           detail={"action": action, "detail": detail})
        await HUB.emit("audit", row)
        await HUB.emit("case", {"case_id": case_id, "alert_id": case["alert_id"]})
        return db.q1("SELECT * FROM cases WHERE case_id=?", (case_id,))

    # ------------------------------------------------------------------ customer reporting
    async def customer_report(self, account_id: str, txn_id: str, auth_id: str | None) -> dict[str, Any]:
        self.check_auth(auth_id, account_id)
        t = load_txn(txn_id)
        if not t or t["sender_id"] != account_id:
            raise PaymentError(404, "Transaction not found")
        dec = {"severity": "HIGH", "indicators": [{"code": "CUSTOMER_REPORTED", "source": "CUSTOMER", "text": "Customer reported this payment as unrecognised"}]}
        alert = await self._create_alert(txn_id, account_id, t["risk_score"], dec, t["correlation_id"], "CUSTOMER_REPORT")
        await HUB.emit("alert", alert)
        return alert


class _Hook(StageHook):
    def __init__(self, platform: Platform, ctx):
        self.p, self.ctx = platform, ctx

    async def begin(self, key: str) -> None:
        await self.p._dwell()
        await self.p._stage(self.ctx, key, "running")

    async def end(self, key: str, result: dict[str, Any]) -> None:
        state = result.get("state")
        status = "complete" if state == "complete" else "unavailable"
        detail = result.get("note") if status == "complete" else result.get("reason")
        await self.p._stage(self.ctx, key, status, ms=result.get("latency_ms"), score=result.get("score"), detail=detail)
