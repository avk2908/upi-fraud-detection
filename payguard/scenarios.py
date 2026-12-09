"""Payment scenarios = *test conditions*, never predetermined fraud labels.

A scenario only builds payment requests (who, how much, how fast). Risk scores, fusion and the
final decision always come from the live models + policy engine.
"""
from __future__ import annotations

import asyncio
import random
from typing import Any

from payguard import db
from payguard.seed import EXTERNAL_DEMO_VPAS

SCENARIOS = [
    {"id": "normal", "name": "Normal payment", "icon": "check", "expectation": "Familiar beneficiary, typical amount, normal frequency. Goes through the normal risk workflow and can be approved.",
     "tests": "Baseline behaviour"},
    {"id": "high_value", "name": "Unusually high-value payment", "icon": "trend", "expectation": "Amount far above this sender's historical average, to a known beneficiary.",
     "tests": "Amount deviation vs history"},
    {"id": "new_beneficiary", "name": "New beneficiary payment", "icon": "user", "expectation": "Payment to an account the sender has never paid before.",
     "tests": "Beneficiary novelty"},
    {"id": "rapid", "name": "Rapid multiple transactions", "icon": "zap", "expectation": "Five payments submitted within seconds.",
     "tests": "Velocity / transaction gap"},
    {"id": "unusual", "name": "Unusual behaviour", "icon": "shuffle", "expectation": "A bank-transfer-type payment with a large deviation from the sender's habitual merchant-sized payments.",
     "tests": "Amount deviation, transaction type, gap"},
    {"id": "combined", "name": "Suspicious combined activity", "icon": "alert", "expectation": "Two quick payments followed by a near-full-balance transfer to a brand-new external beneficiary.",
     "tests": "New beneficiary + unusual amount + velocity + balance drain"},
    {"id": "insufficient", "name": "Insufficient balance", "icon": "wallet", "expectation": "Amount greater than available balance. Rejected by account validation, not by fraud detection.",
     "tests": "Account validation layer"},
    {"id": "duplicate", "name": "Duplicate payment request", "icon": "copy", "expectation": "The same request is submitted twice with one idempotency key. Only one payment may be processed.",
     "tests": "Idempotency"},
]
BY_ID = {s["id"]: s for s in SCENARIOS}


def _round(x: float, step: int) -> float:
    return float(max(step, round(x / step) * step))


def profile(account_id: str) -> dict[str, Any]:
    acct = db.q1("SELECT * FROM accounts WHERE account_id=?", (account_id,))
    if not acct:
        raise KeyError(account_id)
    # baseline behaviour = seeded history only, so earlier scenario payments never inflate "typical"
    typical = db.q1("SELECT AVG(amount) a, COUNT(*) n FROM transactions WHERE sender_id=? AND features_json IS NOT NULL AND source='seed'", (account_id,)) or {"a": None, "n": 0}
    known = db.q("SELECT t.receiver_id, a.name, a.upi_id, a.kind, COUNT(*) c FROM transactions t JOIN accounts a ON a.account_id=t.receiver_id "
                 "WHERE t.sender_id=? AND t.settlement_status='SETTLED' GROUP BY t.receiver_id ORDER BY c DESC", (account_id,))
    known_ids = {k["receiver_id"] for k in known}
    unknown = db.q("SELECT account_id, name, upi_id, kind FROM accounts WHERE kind='customer' AND account_id!=? ORDER BY account_id", (account_id,))
    unknown = [u for u in unknown if u["account_id"] not in known_ids]
    return {"account": acct, "typical": float(typical["a"] or 500), "history": int(typical["n"]), "known": known, "unknown": unknown,
            "available": acct["balance"] - acct["held"]}


def _fit(specs: list[dict[str, Any]], avail: float, share: float = 0.8) -> list[dict[str, Any]]:
    """Scale amounts down so a plan never exceeds what the account can fund (keeps scenarios independent)."""
    total = sum(x["amount"] for x in specs)
    if total <= avail * share or total <= 0:
        return specs
    ratio = max(avail * share, 0) / total
    return [{**x, "amount": float(max(10, int(x["amount"] * ratio // 10 * 10)))} for x in specs]


def plan(scenario_id: str, account_id: str, seed: int, nonce: str = "", amount: float | None = None) -> list[dict[str, Any]]:
    specs = _plan(scenario_id, account_id, seed, nonce, amount)
    if scenario_id in ("insufficient", "combined"):
        return specs  # insufficient must exceed the balance; combined is already sized from the remaining balance
    avail = profile(account_id)["available"]
    if scenario_id == "duplicate":
        one = _fit(specs[:1], avail, 0.4)[0]
        return [one, {**one, "label": "retry"}]
    return _fit(specs, avail)


def _plan(scenario_id: str, account_id: str, seed: int, nonce: str = "", amount: float | None = None) -> list[dict[str, Any]]:
    if scenario_id not in BY_ID:
        raise KeyError(scenario_id)
    p = profile(account_id)
    rng = random.Random(f"{seed}:{scenario_id}:{account_id}:{nonce}")
    acct, typ, avail = p["account"], p["typical"], p["available"]
    cap = min(acct["per_txn_limit"] * 0.9, avail * 0.7)

    def pay(to, amt, channel=None, note=None, gap=0, **kw):
        kind = to.get("kind", "external")
        return {"receiver_vpa": to["upi_id"], "receiver_name": to.get("name", "Unregistered UPI ID"), "amount": float(amt),
                "channel": channel or ("MERCHANT" if kind == "merchant" else "P2P"), "note": note, "gap_ms": gap, "scenario_id": scenario_id, **kw}

    ext_vpa0, ext_name0 = EXTERNAL_DEMO_VPAS[rng.randrange(len(EXTERNAL_DEMO_VPAS))]
    p["unknown"] = p["unknown"] or [{"account_id": "EXT", "name": ext_name0, "upi_id": ext_vpa0, "kind": "external"}]
    p["known"] = p["known"] or p["unknown"]
    contacts = [k for k in p["known"] if k["kind"] == "customer"] or p["known"]
    known = rng.choice(p["known"][:5])
    if scenario_id == "normal":
        to = known or p["unknown"][0]
        return [pay(to, amount if amount else _round(typ * rng.uniform(0.7, 1.3), 10), note="Regular payment")]
    if scenario_id == "high_value":
        to = rng.choice(contacts)
        return [pay(to, min(_round(max(typ * 45, 30000), 500), _round(cap, 500)), channel="P2P", note="Large transfer")]
    if scenario_id == "new_beneficiary":
        to = rng.choice(p["unknown"])
        return [pay(to, _round(typ * rng.uniform(1.5, 3), 10), channel="P2P", note="First payment to this person")]
    if scenario_id == "rapid":
        picks = [rng.choice(p["known"][:5]) for _ in range(5)]
        return [pay(t, _round(typ * rng.uniform(0.8, 1.2), 10), note=f"Rapid payment {i + 1}/5", gap=600) for i, t in enumerate(picks)]
    if scenario_id == "unusual":
        to = rng.choice(contacts)
        return [pay(to, _round(min(typ * 22, cap * 0.7), 100), channel="BANK_TRANSFER", note="Bank transfer")]
    if scenario_id == "combined":
        ext_vpa, ext_name = rng.choice(EXTERNAL_DEMO_VPAS)
        small = [pay(rng.choice(p["known"][:5]), _round(typ * rng.uniform(0.8, 1.3), 10), note="Quick payment", gap=600) for _ in range(2)]
        # the two quick payments reserve funds first, so size the drain from what will remain
        remaining = avail - sum(s["amount"] for s in small)
        drain = min(_round(remaining * 0.92, 100), _round(acct["per_txn_limit"] * 0.95, 100), remaining - 500)
        return small + [pay({"upi_id": ext_vpa, "name": ext_name}, max(drain, 100), channel="BANK_TRANSFER", note="Urgent transfer")]
    if scenario_id == "insufficient":
        to = known or p["unknown"][0]
        return [pay(to, _round(avail + 1500, 100), note="More than I have")]
    if scenario_id == "duplicate":
        to = known or p["unknown"][0]
        key = f"DUP-{seed}-{account_id}-{nonce or 'x'}"
        one = pay(to, amount if amount else _round(typ * rng.uniform(0.7, 1.3), 10), note="Tap twice", idempotency_key=key, gap=300)
        return [one, {**one, "label": "retry"}]
    raise KeyError(scenario_id)


async def run_plan(platform, account_id: str, auth_id: str, scenario_id: str, seed: int, source: str, nonce: str = "", amount: float | None = None,
                   wait: bool = True, specs: list[dict[str, Any]] | None = None, on_submit=None) -> list[dict[str, Any]]:
    specs = specs if specs is not None else plan(scenario_id, account_id, seed, nonce, amount)
    results, tasks = [], []
    for spec in specs:
        res = await platform.submit_payment({"sender_id": account_id, "auth_id": auth_id, "source": source, **{k: spec[k] for k in ("receiver_vpa", "receiver_name", "amount", "channel", "note", "scenario_id")},
                                             "idempotency_key": spec.get("idempotency_key")})
        results.append({"txn_id": res["txn"]["txn_id"], "duplicate": res["duplicate"], "spec": spec})
        if on_submit:
            on_submit(results[-1])
        if res.get("task"):
            tasks.append(res["task"])
        if spec.get("gap_ms"):
            await asyncio.sleep(spec["gap_ms"] / 1000)
    if wait and tasks:
        await asyncio.gather(*tasks, return_exceptions=True)
    return results
