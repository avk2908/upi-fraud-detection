"""End-to-end lifecycle tests for the PAYGUARD platform (real models, temp database)."""
import asyncio
import os
import tempfile
import warnings

import pytest

warnings.filterwarnings("ignore")
_tmp = tempfile.mkdtemp()
os.environ["PAYGUARD_DB"] = os.path.join(_tmp, "test.sqlite3")

from payguard import db, policy, scenarios  # noqa: E402
from payguard.demo import DemoController  # noqa: E402
from payguard.events import RUNTIME  # noqa: E402
from payguard.paths import MODELS, SURROGATE_DIR  # noqa: E402
from payguard.service import Platform, PaymentError  # noqa: E402

HAVE_MODELS = (SURROGATE_DIR / "xgb_model.pkl").exists() or (MODELS / "xgb_model.pkl").exists()
pytestmark = pytest.mark.skipif(not HAVE_MODELS, reason="run `python -m payguard.bootstrap_models` first")

A1, A2 = "C100100001", "C100100002"


@pytest.fixture(scope="module")
def env():
    db.init_db()
    RUNTIME.stage_dwell_ms = 0
    RUNTIME.speed = 20
    p = Platform()
    demo = DemoController(p)
    return p, demo


def run(coro):
    return asyncio.get_event_loop_policy().new_event_loop().run_until_complete(coro)


def balances():
    return {r["account_id"]: (r["balance"], r["held"]) for r in db.q("SELECT account_id, balance, held FROM accounts")}


async def pay(p, sender, vpa, amount, key=None, channel="P2P"):
    auth = await p.verify_pin(sender, "1234")
    res = await p.submit_payment({"sender_id": sender, "auth_id": auth["auth_id"], "receiver_vpa": vpa, "amount": amount, "channel": channel, "idempotency_key": key})
    if res.get("task"):
        await res["task"]
    return res


def test_reset_and_models_real(env):
    p, demo = env
    run(demo.reset(7))
    assert db.q1("SELECT COUNT(*) n FROM accounts WHERE kind='customer'")["n"] == 8
    assert all(m["state"] == "ready" for k, m in p.models.status.items() if k in ("xgboost", "isolation_forest", "lstm", "hgnn"))


def test_normal_payment_settles_atomically(env):
    p, demo = env
    run(demo.reset(7))
    before = balances()
    vpa = db.q1("SELECT upi_id FROM accounts WHERE account_id=?", (A2,))["upi_id"]
    res = run(pay(p, A1, vpa, 100))
    t = db.q1("SELECT * FROM transactions WHERE txn_id=?", (res["txn"]["txn_id"],))
    assert t["fusion_json"] and t["components_json"], "real model output must be stored"
    after = balances()
    if t["status"] == "SETTLED":
        assert after[A1][0] == before[A1][0] - 100 and after[A2][0] == before[A2][0] + 100
    else:  # held for review: funds reserved, never settled
        assert t["settlement_status"] == "NONE" and after[A1][0] == before[A1][0] and after[A1][1] == 100


def test_insufficient_funds_is_not_fraud_and_moves_nothing(env):
    p, demo = env
    run(demo.reset(7))
    before = balances()
    vpa = db.q1("SELECT upi_id FROM accounts WHERE account_id=?", (A2,))["upi_id"]
    res = run(pay(p, A1, vpa, before[A1][0] + 500))
    t = db.q1("SELECT * FROM transactions WHERE txn_id=?", (res["txn"]["txn_id"],))
    assert t["outcome"] == "DECLINED" and t["reason_category"] == "INSUFFICIENT_FUNDS" and t["risk_score"] is None
    assert balances() == before
    assert db.q1("SELECT COUNT(*) n FROM alerts")["n"] == 0


def test_duplicate_request_processed_once(env):
    p, demo = env
    run(demo.reset(7))
    vpa = db.q1("SELECT upi_id FROM accounts WHERE account_id=?", (A2,))["upi_id"]

    async def go():
        auth = await p.verify_pin(A1, "1234")
        req = {"sender_id": A1, "auth_id": auth["auth_id"], "receiver_vpa": vpa, "amount": 250, "channel": "P2P", "idempotency_key": "K-1"}
        first, second = await asyncio.gather(p.submit_payment(req), p.submit_payment(req))
        await asyncio.gather(*[r["task"] for r in (first, second) if r.get("task")])
        with pytest.raises(PaymentError) as e:
            await p.submit_payment({**req, "amount": 999})
        assert e.value.status == 409
        return first, second
    first, second = run(go())
    assert sorted([first["duplicate"], second["duplicate"]]) == [False, True]
    assert first["txn"]["txn_id"] == second["txn"]["txn_id"]
    assert db.q1("SELECT COUNT(*) n FROM transactions WHERE idempotency_key='K-1'")["n"] == 1
    assert db.q1("SELECT COUNT(*) n FROM ledger WHERE txn_id=? AND kind='DEBIT'", (first["txn"]["txn_id"],))["n"] <= 1


def test_unavailable_model_never_substituted_and_fallback_routes(env):
    p, demo = env
    run(demo.reset(7))
    saved = dict(p.models.status["hgnn"])
    p.models.status["hgnn"] = {"state": "unavailable", "reason": "test: artifact removed"}
    try:
        vpa = db.q1("SELECT upi_id FROM accounts WHERE account_id=?", (A2,))["upi_id"]
        res = run(pay(p, A1, vpa, 100))
        t = db.q1("SELECT * FROM transactions WHERE txn_id=?", (res["txn"]["txn_id"],))
        comps, fusion = db.jload(t["components_json"]), db.jload(t["fusion_json"])
        assert comps["hgnn"]["state"] == "unavailable" and comps["hgnn"]["score"] is None
        assert fusion["state"] == "unavailable" and fusion["score"] is None  # not silently renormalised
        assert t["decision"] == "REQUIRE_REVIEW" and t["decision_source"] == "FALLBACK"
        assert t["hold_state"] == "HELD" and t["settlement_status"] == "NONE"
    finally:
        p.models.status["hgnn"] = saved


def test_hold_release_and_reject_paths(env):
    p, demo = env
    run(demo.reset(7))
    before = balances()
    ext = "newperson@fastpay"
    res = run(pay(p, A1, ext, 30000, channel="BANK_TRANSFER"))
    t = db.q1("SELECT * FROM transactions WHERE txn_id=?", (res["txn"]["txn_id"],))
    assert t["status"] == "ON_HOLD", t["status"]  # new_beneficiary_high_value rule
    assert db.q1("SELECT COUNT(*) n FROM alerts WHERE txn_id=?", (t["txn_id"],))["n"] == 1
    assert db.q1("SELECT COUNT(*) n FROM cases WHERE txn_id=?", (t["txn_id"],))["n"] == 1  # HIGH/CRITICAL auto-case
    assert balances()[A1] == (before[A1][0], 30000)
    with pytest.raises(PaymentError):
        run(p.analyst_action(t["txn_id"], "release", "Not An Analyst", "x"))
    run(p.analyst_action(t["txn_id"], "reject", "Riya Kapoor", "Customer could not confirm beneficiary"))
    assert balances()[A1] == before[A1] and db.q1("SELECT outcome FROM transactions WHERE txn_id=?", (t["txn_id"],))["outcome"] == "DECLINED"
    with pytest.raises(PaymentError):  # cannot act twice
        run(p.analyst_action(t["txn_id"], "release", "Riya Kapoor", "again"))
    res2 = run(pay(p, A1, ext, 30000, channel="BANK_TRANSFER"))
    run(p.analyst_action(res2["txn"]["txn_id"], "release", "Riya Kapoor", "Verified with customer"))
    assert balances()[A1] == (before[A1][0] - 30000, 0)
    audit_actions = {r["action"] for r in db.q("SELECT action FROM audit")}
    assert {"PAYMENT_INITIATED", "AUTHENTICATION_COMPLETED", "RISK_ASSESSMENT_GENERATED", "TRANSACTION_PLACED_ON_HOLD", "ALERT_GENERATED", "ANALYST_ACTION", "PAYMENT_SETTLED", "ACCOUNT_BALANCE_UPDATE"} <= audit_actions


def test_audit_is_append_only(env):
    import sqlite3
    with db.tx() as c:
        db.audit(c, "TEST_EVENT")
    with pytest.raises(sqlite3.DatabaseError):
        with db.tx() as c:
            c.execute("UPDATE audit SET action='X'")
    with pytest.raises(sqlite3.DatabaseError):
        with db.tx() as c:
            c.execute("DELETE FROM audit")


def test_disabled_gateway_is_technical_failure_without_money_movement(env):
    p, demo = env
    run(demo.reset(7))
    before = balances()
    with db.tx() as c:
        c.execute("UPDATE adapters SET enabled=0 WHERE name='upi_gateway'")
    vpa = db.q1("SELECT upi_id FROM accounts WHERE account_id=?", (A2,))["upi_id"]
    res = run(pay(p, A1, vpa, 100))
    t = db.q1("SELECT * FROM transactions WHERE txn_id=?", (res["txn"]["txn_id"],))
    assert t["outcome"] == "FAILED" and t["reason_category"] == "TECHNICAL_FAILURE"
    assert balances() == before


def test_scenarios_and_batch_are_deterministic(env):
    p, demo = env
    run(demo.reset(11))
    a = [(s["receiver_vpa"], s["amount"]) for s in scenarios.plan("combined", A1, 11, "n")]
    b = [(s["receiver_vpa"], s["amount"]) for s in scenarios.plan("combined", A1, 11, "n")]
    assert a == b and len(a) == 3
    assert scenarios.plan("rapid", A1, 11, "z")[0]["amount"] == scenarios.plan("rapid", A1, 11, "z")[0]["amount"]
