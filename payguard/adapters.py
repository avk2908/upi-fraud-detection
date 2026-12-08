"""Pluggable integration layer.

Each integration is defined by an abstract *port*. Only SIMULATED implementations exist.
Replacing one with an authorised real integration means implementing the port and registering
it; the orchestrator never talks to anything except the ports. Nothing here connects to UPI,
NPCI, a bank or a KYC provider.
"""
from __future__ import annotations

import abc
import asyncio
import inspect
import random
import re
import time
from typing import Any, Awaitable, Callable

from payguard import db, ledger
from payguard.events import HUB, RUNTIME


class AdapterError(Exception):
    def __init__(self, message: str, kind: str = "ERROR"):
        super().__init__(message)
        self.kind = kind


class AdapterUnavailable(AdapterError):
    def __init__(self, message: str):
        super().__init__(message, "UNAVAILABLE")


DEFAULTS = {
    "upi_gateway": ("Simulated Payment Gateway / UPI Adapter", 45, 2000, 2),
    "core_banking": ("Simulated Core Banking Adapter", 60, 3000, 2),
    "fraud_detection": ("PAYGUARD Fraud Detection Adapter", 20, 30000, 1),
    "kyc": ("Simulated KYC Verification Adapter", 70, 2500, 2),
    "notification": ("Simulated Notification Adapter", 30, 2000, 1),
    "case_management": ("Simulated Case Management Adapter", 40, 2500, 1),
}


def seed_adapters(conn) -> None:
    conn.execute("DELETE FROM adapters")
    for name, (label, lat, timeout, retries) in DEFAULTS.items():
        conn.execute("INSERT INTO adapters(name,label,enabled,timeout_ms,retries,base_latency_ms) VALUES (?,?,?,?,?,?)", (name, label, 1, timeout, retries, lat))


def _brief(obj: Any, limit: int = 400) -> str:
    if isinstance(obj, dict):
        obj = {k: v for k, v in obj.items() if k not in ("audit_rows", "account")}
    text = db.jdump(obj)
    return text if len(text) <= limit else text[:limit] + "…"


class Connector:
    """Shared resilience wrapper: enable flag, simulated latency, timeout, retry, failure injection, metrics, logs."""
    name = ""

    async def invoke(self, op: str, request: Any, fn: Callable[[], Any | Awaitable[Any]], correlation_id: str | None = None) -> Any:
        cfg = db.q1("SELECT * FROM adapters WHERE name=?", (self.name,))
        if cfg is None:
            raise AdapterUnavailable(f"{self.name} is not registered")
        if not cfg["enabled"]:
            await HUB.emit("audit", self._log(op, correlation_id, request, {"error": "adapter disabled"}, 0.0, "DISABLED", 0))
            await HUB.emit("adapter", {"name": self.name, "op": op, "status": "DISABLED"})
            raise AdapterUnavailable(f"{cfg['label']} is disabled")
        attempts = int(cfg["retries"]) + 1
        last_err = "unknown"
        for attempt in range(1, attempts + 1):
            started = time.perf_counter()
            status, result = "OK", None
            rng = random.Random(f"{db.get_meta('seed') or 0}:{self.name}:{cfg['req_count']}:{attempt}")
            latency = max(1.0, cfg["base_latency_ms"] * (0.7 + 0.6 * rng.random()))
            try:
                if latency > cfg["timeout_ms"]:
                    await asyncio.sleep(cfg["timeout_ms"] / 1000 / max(RUNTIME.speed, 0.1))
                    raise AdapterError(f"timeout after {cfg['timeout_ms']} ms", "TIMEOUT")
                await asyncio.sleep(latency / 1000 / max(RUNTIME.speed, 0.1))
                injected = self._consume_fail_next() or rng.random() < float(cfg["failure_rate"] or 0)
                if injected:
                    raise AdapterError("simulated connector failure (injected)", "INJECTED")
                value = fn()
                result = await asyncio.wait_for(value, cfg["timeout_ms"] / 1000) if inspect.isawaitable(value) else value
            except ledger.BusinessError as exc:
                ms = (time.perf_counter() - started) * 1000
                self._count(True, ms, None)
                await HUB.emit("audit", self._log(op, correlation_id, request, {"rejected": f"{type(exc).__name__}: {exc}"}, ms, "REJECTED", attempt))
                raise
            except asyncio.TimeoutError:
                status, last_err = "TIMEOUT", f"timeout after {cfg['timeout_ms']} ms"
            except AdapterError as exc:
                status, last_err = exc.kind, str(exc)
            except Exception as exc:  # noqa: BLE001
                status, last_err = "ERROR", f"{type(exc).__name__}: {exc}"
            ms = (time.perf_counter() - started) * 1000
            if status == "OK":
                self._count(True, ms, None)
                await HUB.emit("audit", self._log(op, correlation_id, request, result, ms, "OK", attempt))
                await HUB.emit("adapter", {"name": self.name, "op": op, "status": "OK", "latency_ms": ms})
                return result
            self._count(False, ms, last_err)
            await HUB.emit("audit", self._log(op, correlation_id, request, {"error": last_err}, ms, status, attempt))
            await HUB.emit("adapter", {"name": self.name, "op": op, "status": status, "latency_ms": ms})
            cfg = db.q1("SELECT * FROM adapters WHERE name=?", (self.name,)) or cfg
        raise AdapterError(f"{cfg['label']}: {last_err} (after {attempts} attempts)", "FAILED")

    def _consume_fail_next(self) -> bool:
        with db.tx() as c:
            r = c.execute("SELECT fail_next FROM adapters WHERE name=?", (self.name,)).fetchone()
            if r and r["fail_next"] > 0:
                c.execute("UPDATE adapters SET fail_next=fail_next-1 WHERE name=?", (self.name,))
                return True
        return False

    def _count(self, ok: bool, ms: float, err: str | None) -> None:
        with db.tx() as c:
            if ok:
                c.execute("UPDATE adapters SET req_count=req_count+1, ok_count=ok_count+1, last_success=?, last_latency_ms=?, total_latency_ms=total_latency_ms+?, status='CONNECTED' WHERE name=?", (db.utcnow(), ms, ms, self.name))
            else:
                c.execute("UPDATE adapters SET req_count=req_count+1, fail_count=fail_count+1, last_error=?, last_latency_ms=?, total_latency_ms=total_latency_ms+?, status='DEGRADED' WHERE name=?", (err, ms, ms, self.name))

    def _log(self, op, corr, request, response, ms, status, attempt) -> dict[str, Any]:
        with db.tx() as c:
            c.execute("INSERT INTO adapter_logs(ts,adapter,op,correlation_id,request,response,latency_ms,status,attempt) VALUES (?,?,?,?,?,?,?,?,?)",
                      (db.utcnow(), self.name, op, corr, _brief(request), _brief(response), ms, status, attempt))
            row = db.audit(c, "CONNECTOR_INTERACTION", actor=f"adapter:{self.name}", entity_type="adapter", entity_id=self.name,
                     status="OK" if status == "OK" else "ERROR", correlation_id=corr, detail={"op": op, "status": status, "latency_ms": round(ms, 1), "attempt": attempt, "simulated": True})
        return row

    async def ping(self) -> dict[str, Any]:
        return await self.invoke("ping", {}, lambda: {"pong": True, "simulated": True})


# ---- ports (what a real integration must implement) -----------------------------------

class PaymentGatewayPort(Connector, abc.ABC):
    name = "upi_gateway"
    @abc.abstractmethod
    async def validate(self, req: dict[str, Any], corr: str) -> dict[str, Any]: ...
    @abc.abstractmethod
    async def authorise(self, txn: dict[str, Any], corr: str) -> dict[str, Any]: ...


class CoreBankingPort(Connector, abc.ABC):
    name = "core_banking"
    @abc.abstractmethod
    async def get_account(self, account_id: str, corr: str) -> dict[str, Any] | None: ...
    @abc.abstractmethod
    async def resolve_beneficiary(self, vpa: str, corr: str) -> dict[str, Any]: ...
    @abc.abstractmethod
    async def hold(self, txn: dict[str, Any], fields: dict[str, Any], corr: str) -> dict[str, Any]: ...
    @abc.abstractmethod
    async def settle(self, txn: dict[str, Any], fields: dict[str, Any], corr: str, from_hold: bool) -> dict[str, Any]: ...
    @abc.abstractmethod
    async def release(self, txn: dict[str, Any], fields: dict[str, Any], corr: str) -> dict[str, Any]: ...


class FraudDetectionPort(Connector, abc.ABC):
    name = "fraud_detection"
    @abc.abstractmethod
    async def assess(self, ctx: dict[str, Any], hook: "StageHook", corr: str) -> dict[str, Any]: ...


class KycPort(Connector, abc.ABC):
    name = "kyc"
    @abc.abstractmethod
    async def verify(self, account_id: str, corr: str) -> dict[str, Any]: ...


class NotificationPort(Connector, abc.ABC):
    name = "notification"
    @abc.abstractmethod
    async def send(self, account_id: str, title: str, body: str, txn_id: str | None, kind: str, corr: str) -> dict[str, Any]: ...


class CaseManagementPort(Connector, abc.ABC):
    name = "case_management"
    @abc.abstractmethod
    async def open_case(self, alert: dict[str, Any], priority: str, corr: str) -> dict[str, Any]: ...


class StageHook(abc.ABC):
    @abc.abstractmethod
    async def begin(self, key: str) -> None: ...
    @abc.abstractmethod
    async def end(self, key: str, result: dict[str, Any]) -> None: ...


# ---- simulated implementations --------------------------------------------------------

VPA_RE = re.compile(r"^[a-zA-Z0-9._-]{2,}@[a-zA-Z]{2,}$")


class SimulatedGateway(PaymentGatewayPort):
    async def validate(self, req, corr):
        def run():
            if not VPA_RE.match(req["receiver_vpa"]):
                return {"ok": False, "code": "INVALID_VPA", "message": "Recipient UPI ID format is invalid"}
            if req["amount"] <= 0 or req["amount"] > 1_000_000:
                return {"ok": False, "code": "INVALID_AMOUNT", "message": "Amount must be between 0 and 10,00,000"}
            if req["receiver_vpa"].lower() == req["sender_vpa"].lower():
                return {"ok": False, "code": "SELF_PAYMENT", "message": "You cannot pay yourself"}
            return {"ok": True, "gateway_ref": f"SIM-GW-{req['txn_id'][-6:]}", "simulated": True}
        return await self.invoke("validate_payment", {k: req[k] for k in ("txn_id", "amount", "receiver_vpa")}, run, corr)

    async def authorise(self, txn, corr):
        return await self.invoke("authorise_payment", {"txn_id": txn["txn_id"], "amount": txn["amount"]},
                                 lambda: {"authorised": True, "auth_code": f"SIM-AUTH-{txn['txn_id'][-6:]}", "simulated": True}, corr)


class SimulatedCoreBanking(CoreBankingPort):
    async def get_account(self, account_id, corr):
        return await self.invoke("get_account", {"account_id": account_id}, lambda: db.q1("SELECT * FROM accounts WHERE account_id=?", (account_id,)), corr)

    async def resolve_beneficiary(self, vpa, corr):
        def run():
            row = db.q1("SELECT * FROM accounts WHERE lower(upi_id)=lower(?)", (vpa,))
            if row:
                return {"found": True, "internal": True, "account": row}
            if vpa.lower().endswith("@payguard"):
                return {"found": False, "internal": True, "account": None}
            return {"found": True, "internal": False, "account": None}
        return await self.invoke("resolve_beneficiary", {"vpa": vpa}, run, corr)

    def _atomic(self, op, txn, fields, corr, body):
        def run():
            with db.tx() as c:
                result = body(c)
                audit_rows = [db.audit(c, "ACCOUNT_BALANCE_UPDATE", actor="core_banking", entity_type="account", entity_id=txn["sender_id"], correlation_id=corr, detail={"txn_id": txn["txn_id"], "op": op, "amount": txn["amount"]})]
                if op in ("settle", "settle_from_hold"):
                    audit_rows.append(db.audit(c, "PAYMENT_SETTLED", actor="core_banking", entity_type="transaction", entity_id=txn["txn_id"], correlation_id=corr, detail={"amount": txn["amount"], "internal_credit": result.get("credited_internal")}))
                elif op == "hold":
                    audit_rows.append(db.audit(c, "FUNDS_HELD", actor="core_banking", entity_type="transaction", entity_id=txn["txn_id"], correlation_id=corr, detail={"amount": txn["amount"], "settled": False}))
                elif op == "release":
                    audit_rows.append(db.audit(c, "HOLD_RELEASED", actor="core_banking", entity_type="transaction", entity_id=txn["txn_id"], correlation_id=corr, detail={"amount": txn["amount"], "settled": False}))
            result["audit_rows"] = audit_rows
            return result
        return run

    async def hold(self, txn, fields, corr):
        return await self.invoke("place_hold", {"txn_id": txn["txn_id"], "amount": txn["amount"]}, self._atomic("hold", txn, fields, corr, lambda c: ledger.place_hold(c, txn, fields)), corr)

    async def settle(self, txn, fields, corr, from_hold):
        op = "settle_from_hold" if from_hold else "settle"
        return await self.invoke(op, {"txn_id": txn["txn_id"], "amount": txn["amount"]}, self._atomic(op, txn, fields, corr, lambda c: ledger.settle(c, txn, fields, from_hold)), corr)

    async def release(self, txn, fields, corr):
        return await self.invoke("release_hold", {"txn_id": txn["txn_id"], "amount": txn["amount"]}, self._atomic("release", txn, fields, corr, lambda c: (ledger.release_hold(c, txn, fields), {})[1]), corr)


class SimulatedKyc(KycPort):
    async def verify(self, account_id, corr):
        def run():
            row = db.q1("SELECT kyc_status FROM accounts WHERE account_id=?", (account_id,))
            return {"account_id": account_id, "status": row["kyc_status"] if row else "UNKNOWN", "simulated": True}
        return await self.invoke("verify_kyc", {"account_id": account_id}, run, corr)


class SimulatedNotification(NotificationPort):
    async def send(self, account_id, title, body, txn_id, kind, corr):
        def run():
            with db.tx() as c:
                cur = c.execute("INSERT INTO notifications(account_id,ts,channel,title,body,txn_id,status,kind) VALUES (?,?,?,?,?,?,?,?)",
                                (account_id, db.utcnow(), "PUSH+SMS (simulated)", title, body, txn_id, "SENT", kind))
            return {"notification_id": cur.lastrowid, "delivered": "simulated", "simulated": True}
        return await self.invoke("send_notification", {"account_id": account_id, "title": title, "txn_id": txn_id}, run, corr)


class SimulatedCaseManagement(CaseManagementPort):
    async def open_case(self, alert, priority, corr):
        def run():
            case_id = db.new_id("CASE")
            now = db.utcnow()
            with db.tx() as c:
                c.execute("INSERT INTO cases(case_id,alert_id,txn_id,account_id,status,priority,created_at,updated_at,run_id) VALUES (?,?,?,?,?,?,?,?,?)",
                          (case_id, alert["alert_id"], alert["txn_id"], alert["account_id"], "OPEN", priority, now, now, db.get_meta("run_id", c)))
                c.execute("UPDATE alerts SET case_id=?, status='CASE_OPEN' WHERE alert_id=?", (case_id, alert["alert_id"]))
                c.execute("INSERT INTO case_events(case_id,ts,actor,action,detail) VALUES (?,?,?,?,?)", (case_id, now, "SYSTEM", "CASE_OPENED", f"Opened for alert {alert['alert_id']} (priority {priority})"))
            return {"case_id": case_id, "simulated": True}
        return await self.invoke("open_case", {"alert_id": alert["alert_id"], "priority": priority}, run, corr)


class SimulatedFraudDetection(FraudDetectionPort):
    """Wraps the in-process PAYGUARD ModelService behind the connector contract."""

    def __init__(self, models):
        self.models = models

    async def assess(self, ctx, hook, corr):
        from payguard.ml import WEIGHTS
        async def run():
            comps: dict[str, dict[str, Any]] = {}
            for key in WEIGHTS:
                await hook.begin(key)
                kwargs = {"features": ctx["features"], "sequence": ctx["sequence"], "graph_events": ctx["graph_events"]}
                comps[key] = await asyncio.to_thread(self.models.run, key, **kwargs)
                await hook.end(key, comps[key])
            await hook.begin("fusion")
            fusion = self.models.fuse(comps)
            await hook.end("fusion", {"state": fusion["state"], "score": fusion["score"], "reason": fusion["reason"], "latency_ms": 0.0})
            shap = await asyncio.to_thread(self.models.explain, ctx["features"])
            return {"components": comps, "fusion": fusion, "shap": shap}
        return await self.invoke("assess_transaction", {"txn_id": ctx["txn_id"], "models": list(WEIGHTS)}, run, corr)


def build_registry(models) -> dict[str, Connector]:
    return {c.name: c for c in (SimulatedGateway(), SimulatedCoreBanking(), SimulatedFraudDetection(models), SimulatedKyc(), SimulatedNotification(), SimulatedCaseManagement())}
