"""PAYGUARD API. Run:  python -m uvicorn payguard.api:app --port 8000"""
from __future__ import annotations

import asyncio
import contextlib
import time
import warnings
from typing import Any

warnings.filterwarnings("ignore")

from fastapi import FastAPI, HTTPException, Query, Request, WebSocket, WebSocketDisconnect
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, JSONResponse, PlainTextResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

from payguard import customer, db, policy, queries, scenarios, seed as seeder
from payguard.demo import CONFIRM_CLEAR, DemoController
from payguard.events import HUB, RUNTIME
from payguard.paths import FRONTEND_DIST
from payguard.service import Platform, PaymentError, load_txn, summary

STARTED = time.time()
P: Platform
DEMO: DemoController


@contextlib.asynccontextmanager
async def lifespan(_: FastAPI):
    global P, DEMO
    db.init_db()
    P = Platform()
    DEMO = DemoController(P)
    if not db.q1("SELECT 1 x FROM accounts LIMIT 1"):
        seeder.load_environment(42, "auto-bootstrap")
    beat = asyncio.create_task(HUB.heartbeat())
    yield
    beat.cancel()
    for t in list(P.tasks):
        t.cancel()


app = FastAPI(title="PAYGUARD", version="2.0.0", lifespan=lifespan)
app.add_middleware(CORSMiddleware, allow_origins=["*"], allow_methods=["*"], allow_headers=["*"])


@app.exception_handler(PaymentError)
async def payment_error(_: Request, exc: PaymentError):
    return JSONResponse({"detail": exc.message}, status_code=exc.status)


def F(date_from: str | None, date_to: str | None, account: str | None, scenario: str | None) -> dict[str, Any]:
    return {"date_from": date_from, "date_to": date_to, "account": account, "scenario": scenario}


# --------------------------------------------------------------------------- realtime
@app.websocket("/ws/events")
async def ws_events(ws: WebSocket):
    await HUB.connect(ws)
    try:
        while True:
            await ws.receive_text()
    except WebSocketDisconnect:
        HUB.disconnect(ws)
    except Exception:  # noqa: BLE001
        HUB.disconnect(ws)


@app.get("/api/health")
def health():
    t0 = time.perf_counter()
    try:
        n = db.q1("SELECT COUNT(*) n FROM transactions")["n"]
        db_state = {"state": "ok", "latency_ms": (time.perf_counter() - t0) * 1000, "transactions": n}
    except Exception as exc:  # noqa: BLE001
        db_state = {"state": "error", "reason": str(exc)}
    models = P.models.describe()
    adapters = db.q("SELECT name,label,enabled,status,last_success,req_count,fail_count FROM adapters")
    return {"backend": {"state": "ok", "uptime_s": time.time() - STARTED}, "database": db_state, "websocket": {"state": "ok", "clients": len(HUB.clients), "events_sent": HUB.seq},
            "models": {k: v for k, v in models["models"].items()}, "model_provenance": models["provenance"],
            "adapters": [{**a, "state": "disabled" if not a["enabled"] else ("degraded" if a["status"] == "DEGRADED" else "ok")} for a in adapters], "run_id": db.get_meta("run_id")}


# --------------------------------------------------------------------------- customer app
class PinReq(BaseModel):
    account_id: str
    pin: str


class PayReq(BaseModel):
    account_id: str
    auth_id: str
    receiver_vpa: str
    amount: float
    note: str | None = None
    channel: str = "P2P"
    idempotency_key: str | None = None


class SimReq(BaseModel):
    account_id: str
    auth_id: str
    scenario_id: str
    amount: float | None = None


@app.get("/api/pay/customers")
def pay_customers():
    rows = db.q("SELECT account_id,name,upi_id,city,category,kyc_status,balance,held FROM accounts WHERE kind='customer' ORDER BY account_id")
    return {"customers": [{**r, "available": r["balance"] - r["held"]} for r in rows], "demo_pin": seeder.DEMO_PIN, "synthetic": True}


@app.post("/api/pay/session")
async def pay_session(body: dict):
    a = db.q1("SELECT account_id,name FROM accounts WHERE account_id=? AND kind='customer'", (body.get("account_id"),))
    if not a:
        raise HTTPException(404, "Account not found")
    ses = db.new_id("SES")
    with db.tx() as c:
        c.execute("INSERT INTO sessions VALUES (?,?,?,?,?,?,?)", (ses, a["account_id"], db.utcnow(), "Demo browser", "127.0.0.1 (demo)", "Local demo", "ACTIVE"))
    await P.audit("CUSTOMER_SESSION_STARTED", actor=a["account_id"], entity_type="account", entity_id=a["account_id"], detail={"session": ses})
    return {"session_id": ses}


@app.get("/api/pay/home/{account_id}")
def pay_home(account_id: str):
    h = customer.home(account_id)
    if not h:
        raise HTTPException(404, "Account not found")
    return h


@app.get("/api/pay/lookup")
def pay_lookup(account_id: str, vpa: str):
    return customer.lookup(account_id, vpa)


@app.post("/api/pay/auth")
async def pay_auth(body: PinReq):
    return await P.verify_pin(body.account_id, body.pin)


@app.post("/api/pay/payments", status_code=202)
async def pay_submit(body: PayReq):
    res = await P.submit_payment({"sender_id": body.account_id, "auth_id": body.auth_id, "receiver_vpa": body.receiver_vpa, "amount": body.amount, "note": body.note,
                                  "channel": body.channel, "idempotency_key": body.idempotency_key, "source": "customer"})
    t = load_txn(res["txn"]["txn_id"])
    return {"txn_id": t["txn_id"], "duplicate": res["duplicate"], "message": res.get("message"), "payment": customer.public_txn(t)}


@app.get("/api/pay/payments/{txn_id}")
def pay_get(txn_id: str):
    t = load_txn(txn_id)
    if not t:
        raise HTTPException(404, "Payment not found")
    return customer.public_txn(t, detail=True)


@app.get("/api/pay/history/{account_id}")
def pay_history(account_id: str, limit: int = 100):
    rows = db.q("SELECT * FROM transactions WHERE sender_id=? ORDER BY created_at DESC LIMIT ?", (account_id, limit))
    incoming = db.q("SELECT * FROM transactions WHERE receiver_id=? AND settlement_status='SETTLED' AND source!='seed' ORDER BY created_at DESC LIMIT 20", (account_id,))
    return {"payments": [customer.public_txn(t) for t in rows],
            "received": [{"txn_id": t["txn_id"], "from": db.q1("SELECT name FROM accounts WHERE account_id=?", (t["sender_id"],))["name"], "amount": t["amount"], "created_at": t["created_at"]} for t in incoming]}


@app.get("/api/pay/security/{account_id}")
def pay_security(account_id: str):
    return customer.security(account_id)


@app.post("/api/pay/security/{account_id}/action")
async def pay_security_action(account_id: str, body: dict):
    P.check_auth(body.get("auth_id"), account_id)
    action = body.get("action")
    with db.tx() as c:
        if action == "pause_payments":
            c.execute("UPDATE accounts SET payments_paused=? WHERE account_id=?", (1 if body.get("value") else 0, account_id))
        elif action == "set_limit":
            limit = float(body.get("value"))
            if not 500 <= limit <= 200000:
                raise HTTPException(422, "Limit must be between ₹500 and ₹2,00,000")
            c.execute("UPDATE accounts SET per_txn_limit=? WHERE account_id=?", (limit, account_id))
        else:
            raise HTTPException(422, "Unknown action")
        row = db.audit(c, "CUSTOMER_PROTECTION_ACTION", actor=account_id, entity_type="account", entity_id=account_id, detail={"action": action, "value": body.get("value")})
    await HUB.emit("audit", row)
    return customer.security(account_id)


@app.post("/api/pay/report")
async def pay_report(body: dict):
    alert = await P.customer_report(body["account_id"], body["txn_id"], body.get("auth_id"))
    return {"alert_id": alert["alert_id"]}


@app.post("/api/pay/request-money")
async def pay_request(body: dict):
    a, b = body["account_id"], db.q1("SELECT * FROM accounts WHERE lower(upi_id)=lower(?) AND kind='customer'", (body.get("from_vpa", ""),))
    if not b:
        raise HTTPException(404, "Requested customer not found on PAYGUARD (simulated)")
    me = db.q1("SELECT name FROM accounts WHERE account_id=?", (a,))
    amt = float(body["amount"])
    if amt <= 0:
        raise HTTPException(422, "Amount must be positive")
    with db.tx() as c:
        c.execute("INSERT INTO notifications(account_id,ts,channel,title,body,status,kind) VALUES (?,?,?,?,?,?,?)",
                  (b["account_id"], db.utcnow(), "PUSH (simulated)", "Payment request", f"{me['name']} requested ₹{amt:,.2f}" + (f": {body['note']}" if body.get("note") else ""), "SENT", "REQUEST"))
        row = db.audit(c, "MONEY_REQUESTED", actor=a, entity_type="account", entity_id=b["account_id"], detail={"amount": amt})
    await HUB.emit("audit", row)
    return {"ok": True}


@app.post("/api/pay/notifications/{account_id}/read")
def pay_read(account_id: str):
    with db.tx() as c:
        c.execute("UPDATE notifications SET read=1 WHERE account_id=?", (account_id,))
    return {"ok": True}


@app.get("/api/pay/scenarios")
def pay_scenarios(account_id: str, nonce: str = "n0", normal_amount: float | None = None):
    """Previews use the same plan() + nonce that /simulate will execute, so what you see is what runs."""
    out = []
    seed = int(db.get_meta("seed") or 42)
    for s in scenarios.SCENARIOS:
        pl = scenarios.plan(s["id"], account_id, seed, nonce, normal_amount if s["id"] in ("normal", "duplicate") else None)
        out.append({**s, "preview": [{"to": x["receiver_name"], "vpa": x["receiver_vpa"], "amount": x["amount"], "channel": x["channel"], "label": x.get("label")} for x in pl], "count": len(pl)})
    p = scenarios.profile(account_id)
    held = p["account"]["held"]
    return {"scenarios": out, "context": {"typical": p["typical"], "available": p["available"], "held": held, "history": p["history"], "nonce": nonce,
                                          "low_balance": p["available"] < 3000}}


SIM_RUNS: dict[str, dict[str, Any]] = {}


@app.post("/api/pay/simulate")
async def pay_simulate(body: SimReq, nonce: str = "n0"):
    """Start a scenario in the background and return at once; the app polls GET /simulate/{run_id} to watch it happen live."""
    P.check_auth(body.auth_id, body.account_id)
    seed = int(db.get_meta("seed") or 42)
    try:
        specs = scenarios.plan(body.scenario_id, body.account_id, seed, nonce, body.amount)
    except KeyError:
        raise HTTPException(404, "Unknown scenario")
    run_id = db.new_id("SIM")
    run = {"run_id": run_id, "scenario_id": body.scenario_id, "account_id": body.account_id, "done": False, "error": None, "payments": [],
           "planned": [{"to": s["receiver_name"], "amount": s["amount"], "label": s.get("label")} for s in specs]}
    SIM_RUNS[run_id] = run
    for k in list(SIM_RUNS)[:-40]:
        SIM_RUNS.pop(k, None)

    async def go():
        try:
            await scenarios.run_plan(P, body.account_id, body.auth_id, body.scenario_id, seed, "scenario", wait=False, specs=specs,
                                     on_submit=lambda r: run["payments"].append({"txn_id": r["txn_id"], "duplicate": r["duplicate"], "label": r["spec"].get("label"),
                                                                                  "to": r["spec"]["receiver_name"], "amount": r["spec"]["amount"]}))
        except PaymentError as exc:
            run["error"] = exc.message
        except Exception as exc:  # noqa: BLE001
            run["error"] = f"{type(exc).__name__}: {exc}"
        finally:
            run["done"] = True
    task = asyncio.create_task(go())
    P.tasks.add(task); task.add_done_callback(P.tasks.discard)
    return {"run_id": run_id, "planned": run["planned"]}


@app.get("/api/pay/simulate/{run_id}")
def pay_simulate_status(run_id: str):
    run = SIM_RUNS.get(run_id)
    if not run:
        raise HTTPException(404, "Unknown run")
    pays = []
    for p in run["payments"]:
        t = load_txn(p["txn_id"])
        pays.append({**p, "payment": customer.public_txn(t, detail=True) if t else None})
    finished = run["done"] and all(x["payment"] and x["payment"]["outcome"] for x in pays)
    return {**{k: run[k] for k in ("run_id", "scenario_id", "planned", "error")}, "submitted_all": run["done"], "finished": finished, "payments": pays}


# --------------------------------------------------------------------------- ops: monitoring
@app.get("/api/ops/overview")
def ops_overview(date_from: str | None = None, date_to: str | None = None, account: str | None = None, scenario: str | None = None):
    return queries.overview(F(date_from, date_to, account, scenario))


@app.get("/api/ops/transactions")
def ops_transactions(q: str | None = None, status: str | None = None, level: str | None = None, sort: str = "time", limit: int = 200,
                     date_from: str | None = None, date_to: str | None = None, account: str | None = None, scenario: str | None = None):
    return queries.transactions(F(date_from, date_to, account, scenario), q, status, level, sort, min(limit, 1000))


@app.get("/api/ops/transactions/{txn_id}")
def ops_transaction(txn_id: str):
    d = queries.transaction_detail(txn_id)
    if not d:
        raise HTTPException(404, "Transaction not found")
    return d


class ActionReq(BaseModel):
    action: str
    analyst: str
    reason: str = ""


@app.post("/api/ops/transactions/{txn_id}/action")
async def ops_action(txn_id: str, body: ActionReq):
    return await P.analyst_action(txn_id, body.action, body.analyst, body.reason)


@app.get("/api/ops/analysts")
def ops_analysts():
    return seeder.ANALYSTS


@app.get("/api/ops/engine")
def ops_engine():
    recent = db.q("SELECT txn_id, created_at, status, amount, sender_id, stages_json FROM transactions WHERE source!='seed' ORDER BY created_at DESC LIMIT 25")
    return {"models": P.models.describe(), "policy": policy.get_policy(), "stage_dwell_ms": RUNTIME.stage_dwell_ms,
            "recent": [{"txn_id": r["txn_id"], "created_at": r["created_at"], "status": r["status"], "amount": r["amount"], "sender_id": r["sender_id"], "stages": db.jload(r["stages_json"], {})} for r in recent],
            "architecture": [{"id": "xgboost", "name": "XGBoost", "role": "Supervised transaction + behavioural classification (18 features)", "weight": 0.40, "symbol": "B"},
                             {"id": "isolation_forest", "name": "Isolation Forest", "role": "Unsupervised anomaly detection (train-fitted min-max scaling)", "weight": 0.15, "symbol": "A"},
                             {"id": "lstm", "name": "LSTM (FedAvg-trained)", "role": "Sequential analysis of the sender's last 5 transactions (6 features)", "weight": 0.25, "symbol": "S"},
                             {"id": "hgnn", "name": "HGNN", "role": "Heterogeneous Account–Transaction graph attention network", "weight": 0.20, "symbol": "G"}],
            "non_scoring": [{"name": "SHAP", "role": "Feature-level explanation of the XGBoost prediction (not part of the risk score)"},
                            {"name": "FedAvg", "role": "Separate federated *training* experiment for the LSTM - not a risk-scoring component"}]}


@app.get("/api/ops/policy")
def ops_policy():
    return {"policy": policy.get_policy(), "default": policy.DEFAULT_POLICY, "weights_locked": True}


@app.put("/api/ops/policy")
async def ops_policy_update(body: dict):
    cur = policy.get_policy()
    th = {**cur["thresholds"], **body.get("thresholds", {})}
    if not (0 <= th["review"] <= th["hold"] <= th["decline"] <= 1):
        raise HTTPException(422, "Thresholds must satisfy 0 ≤ review ≤ hold ≤ decline ≤ 1")
    fb = body.get("fallback_when_fusion_unavailable", cur["fallback_when_fusion_unavailable"])
    if fb not in ("REQUIRE_REVIEW", "HOLD", "DECLINE"):
        raise HTTPException(422, "Invalid fallback action")
    rules = {k: {**v, **body.get("rules", {}).get(k, {})} for k, v in cur["rules"].items()}
    new = {"thresholds": th, "fallback_when_fusion_unavailable": fb, "rules": rules}
    db.set_setting("policy", new)
    await P.audit("POLICY_UPDATED", actor=body.get("analyst", "ops"), entity_type="policy", entity_id="payment_policy", detail=new)
    return policy.get_policy()


# --------------------------------------------------------------------------- ops: alerts & cases
@app.get("/api/ops/alerts")
def ops_alerts(status: str | None = None, severity: str | None = None):
    return queries.alerts(status, severity)


@app.post("/api/ops/alerts/{alert_id}/open-case")
async def ops_open_case(alert_id: str, body: dict):
    return await P.open_case_for_alert(alert_id, body.get("analyst", ""))


@app.get("/api/ops/cases")
def ops_cases(status: str | None = None):
    return queries.cases(status)


@app.get("/api/ops/cases/{case_id}")
def ops_case(case_id: str):
    c = queries.case_detail(case_id)
    if not c:
        raise HTTPException(404, "Case not found")
    return c


@app.post("/api/ops/cases/{case_id}/action")
async def ops_case_action(case_id: str, body: dict):
    await P.case_action(case_id, body.get("action", ""), body.get("analyst", ""), body)
    return queries.case_detail(case_id)


# --------------------------------------------------------------------------- ops: accounts
@app.get("/api/ops/accounts")
def ops_accounts():
    return queries.accounts()


@app.get("/api/ops/accounts/{account_id}")
def ops_account(account_id: str):
    d = queries.account_detail(account_id)
    if not d:
        raise HTTPException(404, "Account not found")
    return d


@app.get("/api/ops/graph")
def ops_graph(account: str | None = None, limit: int = 120, include_seed: bool = False):
    return queries.graph(account, min(limit, 400), include_seed)


# --------------------------------------------------------------------------- ops: analytics
@app.get("/api/ops/analytics/{section}")
def ops_analytics(section: str, date_from: str | None = None, date_to: str | None = None, account: str | None = None, scenario: str | None = None):
    f = F(date_from, date_to, account, scenario)
    if section == "transactions":
        return queries.transaction_analytics(f)
    if section == "fraud":
        return queries.fraud_analytics(f)
    if section == "models":
        return queries.model_analytics(f, P.models.describe())
    if section == "operations":
        return queries.operational_analytics(f, P.models.describe())
    raise HTTPException(404, "Unknown analytics section")


@app.get("/api/ops/export/{kind}.csv")
def ops_export(kind: str, date_from: str | None = None, date_to: str | None = None, account: str | None = None, scenario: str | None = None):
    try:
        text = queries.export_csv(kind, F(date_from, date_to, account, scenario))
    except ValueError:
        raise HTTPException(404, "Unknown export")
    return PlainTextResponse(text, media_type="text/csv", headers={"Content-Disposition": f'attachment; filename="payguard_{kind}.csv"'})


@app.get("/api/ops/federated")
def ops_federated():
    return queries.federated()


# --------------------------------------------------------------------------- ops: integrations
@app.get("/api/ops/adapters")
def ops_adapters():
    out = []
    for a in db.q("SELECT * FROM adapters ORDER BY rowid"):
        a["logs"] = db.q("SELECT * FROM adapter_logs WHERE adapter=? ORDER BY id DESC LIMIT 8", (a["name"],))
        a["avg_latency_ms"] = a["total_latency_ms"] / a["req_count"] if a["req_count"] else None
        a["simulated"] = True
        a["implementation"] = type(P.adapters[a["name"]]).__name__
        a["port"] = [b.__name__ for b in type(P.adapters[a["name"]]).__mro__ if b.__name__.endswith("Port")][0]
        out.append(a)
    return out


@app.put("/api/ops/adapters/{name}")
async def ops_adapter_update(name: str, body: dict):
    if name not in P.adapters:
        raise HTTPException(404, "Unknown adapter")
    allowed = {"enabled": int, "timeout_ms": int, "retries": int, "base_latency_ms": int, "failure_rate": float}
    sets, vals = [], []
    for k, cast in allowed.items():
        if k in body:
            v = cast(body[k])
            if (k == "failure_rate" and not 0 <= v <= 1) or (k in ("timeout_ms", "base_latency_ms") and v < 1) or (k == "retries" and not 0 <= v <= 5):
                raise HTTPException(422, f"Invalid {k}")
            sets.append(f"{k}=?"); vals.append(v)
    if body.get("fail_next") is not None:
        sets.append("fail_next=?"); vals.append(int(body["fail_next"]))
    if sets:
        with db.tx() as c:
            c.execute(f"UPDATE adapters SET {', '.join(sets)} WHERE name=?", [*vals, name])
            row = db.audit(c, "CONNECTOR_CONFIG_CHANGED", actor=body.get("analyst", "ops"), entity_type="adapter", entity_id=name, detail={k: body[k] for k in body if k != "analyst"})
        await HUB.emit("audit", row)
        await HUB.emit("adapter", {"name": name, "op": "config", "status": "CONFIG"})
    return {"ok": True}


@app.post("/api/ops/adapters/{name}/test")
async def ops_adapter_test(name: str):
    if name not in P.adapters:
        raise HTTPException(404, "Unknown adapter")
    t0 = time.perf_counter()
    try:
        await P.adapters[name].ping()
        return {"ok": True, "latency_ms": (time.perf_counter() - t0) * 1000, "simulated": True}
    except Exception as exc:  # noqa: BLE001
        return {"ok": False, "error": str(exc), "latency_ms": (time.perf_counter() - t0) * 1000, "simulated": True}


# --------------------------------------------------------------------------- ops: audit
@app.get("/api/ops/audit")
def ops_audit(q: str | None = None, action: str | None = None, status: str | None = None, hide_connector: bool = False, limit: int = 300):
    sql, p = "SELECT * FROM audit WHERE 1=1", []
    if q:
        sql += " AND (correlation_id LIKE ? OR entity_id LIKE ? OR actor LIKE ? OR action LIKE ?)"; p += [f"%{q}%"] * 4
    if action:
        sql += " AND action=?"; p.append(action)
    if status:
        sql += " AND status=?"; p.append(status)
    if hide_connector:
        sql += " AND action!='CONNECTOR_INTERACTION'"
    rows = db.q(sql + " ORDER BY id DESC LIMIT ?", p + [min(limit, 2000)])
    return {"events": rows, "actions": [r["action"] for r in db.q("SELECT DISTINCT action FROM audit ORDER BY action")],
            "integrity_note": "Append-only by database trigger (UPDATE/DELETE rejected). Not cryptographically tamper-proof: no hash chain or signing is implemented."}


# --------------------------------------------------------------------------- demo control
@app.get("/api/demo/status")
def demo_status():
    return DEMO.status()


@app.get("/api/demo/scenarios")
def demo_scenarios():
    return scenarios.SCENARIOS


@app.post("/api/demo/reset")
async def demo_reset(body: dict):
    st = await DEMO.reset(int(body.get("seed", 42)), body.get("label", "demo"))
    if body.get("warmup"):
        await DEMO.start_batch(int(body["warmup"]), int(body.get("seed", 42)))
    return st


@app.post("/api/demo/load-accounts")
async def demo_load(body: dict):
    return await DEMO.load_accounts(int(body.get("seed", 42)))


@app.post("/api/demo/clear")
async def demo_clear(body: dict):
    try:
        return await DEMO.clear(body.get("confirm", ""))
    except ValueError as exc:
        raise HTTPException(422, str(exc))


@app.post("/api/demo/runtime")
async def demo_runtime(body: dict):
    return await DEMO.set_runtime(body.get("speed"), body.get("stage_dwell_ms"), body.get("paused"))


@app.post("/api/demo/scenario")
async def demo_scenario(body: dict):
    try:
        return await DEMO.run_scenario(body["account_id"], body["scenario_id"], body.get("amount"))
    except (RuntimeError, KeyError) as exc:
        raise HTTPException(409, str(exc))


@app.post("/api/demo/batch")
async def demo_batch(body: dict):
    try:
        return await DEMO.start_batch(int(body.get("n", 20)), int(body.get("seed", 42)), body.get("mix"))
    except (RuntimeError, ValueError) as exc:
        raise HTTPException(409, str(exc))


@app.post("/api/demo/stop")
async def demo_stop():
    await DEMO.stop()
    return DEMO.status()


# --------------------------------------------------------------------------- frontend
app.mount("/assets", StaticFiles(directory=FRONTEND_DIST / "assets", check_dir=False), name="assets")


@app.get("/{path:path}")
def spa(path: str):
    """Serve the built React app (resolved per request so a rebuild needs no restart)."""
    if path.startswith(("api/", "ws/")):
        raise HTTPException(404)
    index = FRONTEND_DIST / "index.html"
    if not index.exists():
        return PlainTextResponse("PAYGUARD API is running. Frontend not built: run `cd frontend && npm install && npm run build` "
                                 "(or `npm run dev` and open http://localhost:5173).", status_code=200)
    f = (FRONTEND_DIST / path).resolve()
    return FileResponse(f if path and f.is_file() and FRONTEND_DIST.resolve() in f.parents else index)
