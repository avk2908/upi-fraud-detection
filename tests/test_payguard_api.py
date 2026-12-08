"""API-level tests: customer + operations endpoints and WebSocket event stream (real models, temp DB)."""
import os
import tempfile
import time
import warnings

import pytest

warnings.filterwarnings("ignore")
os.environ["PAYGUARD_DB"] = os.path.join(tempfile.mkdtemp(), "api.sqlite3")

from fastapi.testclient import TestClient  # noqa: E402

from payguard.events import RUNTIME  # noqa: E402
from payguard.paths import MODELS, SURROGATE_DIR  # noqa: E402

HAVE_MODELS = (SURROGATE_DIR / "xgb_model.pkl").exists() or (MODELS / "xgb_model.pkl").exists()
pytestmark = pytest.mark.skipif(not HAVE_MODELS, reason="run `python -m payguard.bootstrap_models` first")

A = "C100100002"


@pytest.fixture(scope="module")
def client():
    from payguard.api import app
    with TestClient(app) as c:
        RUNTIME.stage_dwell_ms = 0
        RUNTIME.speed = 20
        c.post("/api/demo/reset", json={"seed": 5})
        yield c


def wait_final(client, txn_id, timeout=60):
    end = time.time() + timeout
    while time.time() < end:
        p = client.get(f"/api/pay/payments/{txn_id}").json()
        if p["outcome"]:
            return p
        time.sleep(0.2)
    raise AssertionError("payment did not finish")


def test_pin_required_and_wrong_pin_rejected(client):
    r = client.post("/api/pay/payments", json={"account_id": A, "auth_id": "AUTH-NOPE", "receiver_vpa": "rohan.iyer@payguard", "amount": 10})
    assert r.status_code == 401
    assert client.post("/api/pay/auth", json={"account_id": A, "pin": "0000"}).status_code == 401


def test_payment_visible_to_both_interfaces_and_streamed_over_websocket(client):
    auth = client.post("/api/pay/auth", json={"account_id": A, "pin": "1234"}).json()["auth_id"]
    with client.websocket_connect("/ws/events") as ws:
        assert ws.receive_json()["type"] == "hello"
        r = client.post("/api/pay/payments", json={"account_id": A, "auth_id": auth, "receiver_vpa": "rohan.iyer@payguard", "amount": 150, "channel": "P2P", "idempotency_key": "ws-1"})
        assert r.status_code == 202
        txn_id = r.json()["txn_id"]
        types = set()
        for _ in range(80):
            m = ws.receive_json()
            types.add(m["type"])
            if m["type"] == "txn_update" and m["data"]["txn_id"] == txn_id:
                break
        assert {"txn_created", "stage", "audit", "txn_update"} <= types
    p = wait_final(client, txn_id)
    assert p["outcome"] in ("SUCCESSFUL", "UNDER_REVIEW", "ON_HOLD")
    ops = client.get(f"/api/ops/transactions/{txn_id}").json()  # same state, operations view
    assert set(ops["components"]) == {"xgboost", "isolation_forest", "lstm", "hgnn"}
    assert ops["fusion"]["formula"].startswith("R = 0.40")
    assert "xgboost" not in str(p).lower() and "risk_score" not in p  # customer view hides model internals


def test_customer_view_explains_hold_without_model_internals(client):
    auth = client.post("/api/pay/auth", json={"account_id": A, "pin": "1234"}).json()["auth_id"]
    r = client.post("/api/pay/payments", json={"account_id": A, "auth_id": auth, "receiver_vpa": "someone.new@fastpay", "amount": 40000, "channel": "BANK_TRANSFER", "idempotency_key": "hold-1"}).json()
    p = wait_final(client, r["txn_id"])
    assert p["outcome"] == "ON_HOLD" and p["funds_reserved"] and not p["settled"]
    assert p["why"] and "score" not in p["message"].lower()
    alerts = client.get("/api/ops/alerts").json()
    assert any(a["txn_id"] == r["txn_id"] for a in alerts)
    cases = client.get("/api/ops/cases").json()
    case = next(c for c in cases if c["txn_id"] == r["txn_id"])
    # false positive + approve releases the hold and settles
    d = client.post(f"/api/ops/cases/{case['case_id']}/action", json={"action": "false_positive", "analyst": "Neha Rao", "note": "Customer confirmed by phone", "txn_action": "approve"}).json()
    assert d["status"] == "FALSE_POSITIVE"
    assert wait_final(client, r["txn_id"])["settled"] is True
    audit = client.get("/api/ops/audit?limit=500").json()["events"]
    assert any(e["action"] == "CASE_ACTION" for e in audit) and any(e["action"] == "PAYMENT_SETTLED" for e in audit)


def test_analytics_and_exports_derive_from_stored_rows(client):
    k = client.get("/api/ops/overview").json()["kpis"]
    assert k["total_transactions"] >= 2 and k["fraud_alerts"] >= 1
    models = client.get("/api/ops/analytics/models").json()
    assert models["research"]["full_model"]["TP"] == 4 and "NO ground truth" in str(models["notes"]) or "no ground-truth" in str(models["notes"]).lower()
    assert client.get("/api/ops/export/transactions.csv").text.startswith("txn_id,")
    g = client.get("/api/ops/graph?limit=50").json()
    assert {n["type"] for n in g["nodes"]} <= {"account", "transaction"}  # only the two real node types


def test_clear_requires_explicit_confirmation(client):
    assert client.post("/api/demo/clear", json={"confirm": "yes"}).status_code == 422
    assert client.post("/api/demo/clear", json={"confirm": "CLEAR DEMO DATA"}).status_code == 200
    assert client.get("/api/ops/overview").json()["kpis"]["total_transactions"] == 0
    client.post("/api/demo/reset", json={"seed": 5})
