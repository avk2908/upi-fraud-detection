"""Payment policy engine.

The risk engine produces a *risk assessment*. This module is separate: it combines that
assessment with limits, account state and explicitly configured business rules to choose an
operational action. A model score is never described as proof of fraud.
"""
from __future__ import annotations

from typing import Any

from payguard import db

ACTIONS = ["APPROVE", "REQUIRE_REVIEW", "HOLD", "DECLINE"]
RANK = {a: i for i, a in enumerate(ACTIONS)}

DEFAULT_POLICY: dict[str, Any] = {
    "version": 1,
    "thresholds": {"review": 0.35, "hold": 0.65, "decline": 0.90},  # defaults mirror models/thresholds.json risk_levels
    "fallback_when_fusion_unavailable": "REQUIRE_REVIEW",  # explicit, configurable: REQUIRE_REVIEW | HOLD | DECLINE
    "rules": {
        "high_value_vs_history": {"enabled": True, "multiple": 5.0, "min_amount": 5000, "min_history": 3, "action": "REQUIRE_REVIEW"},
        "new_beneficiary_high_value": {"enabled": True, "min_amount": 25000, "action": "HOLD"},
        "velocity": {"enabled": True, "window_minutes": 2, "max_payments": 4, "action": "REQUIRE_REVIEW"},
        "kyc_not_verified": {"enabled": True, "action": "REQUIRE_REVIEW"},
        "balance_drain": {"enabled": True, "ratio": 0.9, "min_amount": 20000, "action": "REQUIRE_REVIEW"},
    },
}

CUSTOMER_TEXT = {
    "HIGH_VALUE_VS_HISTORY": "the amount is much higher than your usual payments",
    "NEW_BENEFICIARY_HIGH_VALUE": "this is a large payment to someone you haven't paid before",
    "VELOCITY": "several payments were made in a short time",
    "KYC_NOT_VERIFIED": "your account verification is not complete",
    "BALANCE_DRAIN": "the payment would use almost all of your balance",
    "MODEL_RISK": "our security checks flagged unusual characteristics",
    "FALLBACK_REVIEW": "our automated security checks could not complete",
    "PER_TXN_LIMIT": "the amount exceeds your per-payment limit",
    "DAILY_LIMIT": "this would exceed your daily payment limit",
}


def get_policy() -> dict[str, Any]:
    stored = db.get_setting("policy", None)
    pol = {**DEFAULT_POLICY, "rules": {k: dict(v) for k, v in DEFAULT_POLICY["rules"].items()}, "thresholds": dict(DEFAULT_POLICY["thresholds"])}
    if stored:
        pol["thresholds"].update(stored.get("thresholds", {}))
        pol["fallback_when_fusion_unavailable"] = stored.get("fallback_when_fusion_unavailable", pol["fallback_when_fusion_unavailable"])
        for k, v in stored.get("rules", {}).items():
            if k in pol["rules"]:
                pol["rules"][k].update(v)
    return pol


def evaluate(policy: dict[str, Any], *, amount: float, sender: dict[str, Any], signals: dict[str, Any], fusion: dict[str, Any],
             shap: dict[str, Any], kyc_status: str, available_balance: float) -> dict[str, Any]:
    reasons: list[dict[str, str]] = []
    indicators: list[dict[str, Any]] = []
    action, source, category = "APPROVE", "POLICY", None

    def escalate(new: str, src: str, cat: str | None = None) -> None:
        nonlocal action, source, category
        if RANK[new] > RANK[action]:
            action, source, category = new, src, cat or category

    # 1. hard limits (policy-level, independent of any model)
    if amount > float(sender.get("per_txn_limit") or 1e12):
        reasons.append({"code": "PER_TXN_LIMIT", "source": "LIMIT", "text": f"Amount exceeds the per-payment limit of {sender['per_txn_limit']:,.0f}"})
        return _result("DECLINE", "LIMIT", "POLICY_LIMIT", reasons, indicators, fusion, policy, signals)
    if signals["day_total"] > float(sender.get("daily_limit") or 1e12):
        reasons.append({"code": "DAILY_LIMIT", "source": "LIMIT", "text": f"24h total {signals['day_total']:,.0f} would exceed the daily limit of {sender['daily_limit']:,.0f}"})
        return _result("DECLINE", "LIMIT", "POLICY_LIMIT", reasons, indicators, fusion, policy, signals)

    # 2. model risk assessment -> action via configured thresholds
    th = policy["thresholds"]
    if fusion["state"] == "complete":
        r = fusion["score"]
        if r >= th["decline"]:
            escalate("DECLINE", "MODEL", "FRAUD_RISK")
        elif r >= th["hold"]:
            escalate("HOLD", "MODEL", "FRAUD_RISK")
        elif r >= th["review"]:
            escalate("REQUIRE_REVIEW", "MODEL", "FRAUD_RISK")
        if r >= th["review"]:
            reasons.append({"code": "MODEL_RISK", "source": "MODEL", "text": f"Fused risk {r:.3f} ≥ review threshold {th['review']:.2f} ({fusion['level']})"})
            indicators.append({"code": "MODEL_RISK", "source": "MODEL", "text": f"Fused risk score {r:.3f} ({fusion['level']})"})
            for item in [i for i in shap.get("items", []) if i["contribution"] > 0][:3]:
                indicators.append({"code": "SHAP_" + item["feature"].upper(), "source": "SHAP", "text": f"{item['label']} = {item['value']:,.2f} raises XGBoost risk ({item['contribution']:+.2f})"})
    else:
        fb = policy["fallback_when_fusion_unavailable"]
        escalate(fb, "FALLBACK", "MODEL_UNAVAILABLE")
        reasons.append({"code": "FALLBACK_REVIEW", "source": "FALLBACK", "text": f"Risk fusion unavailable → configured fallback policy: {fb}. {fusion['reason']}"})
        indicators.append({"code": "FUSION_UNAVAILABLE", "source": "FALLBACK", "text": "Model assessment unavailable; routed by fallback policy"})

    # 3. explicitly configured business rules (labelled separately from the model)
    R = policy["rules"]
    hv = R["high_value_vs_history"]
    if hv["enabled"] and signals.get("amount_ratio") and amount >= hv["min_amount"] and signals["amount_ratio"] >= hv["multiple"] and signals["prior_transactions"] >= hv["min_history"]:
        _rule(reasons, indicators, escalate, "HIGH_VALUE_VS_HISTORY", hv["action"], f"Amount is {signals['amount_ratio']:.1f}× the sender's typical {signals['typical_amount']:,.0f} (rule ≥ {hv['multiple']}×)")
    nb = R["new_beneficiary_high_value"]
    if nb["enabled"] and signals["new_beneficiary"] and amount >= nb["min_amount"]:
        _rule(reasons, indicators, escalate, "NEW_BENEFICIARY_HIGH_VALUE", nb["action"], f"First payment to this beneficiary and amount {amount:,.0f} ≥ {nb['min_amount']:,.0f}")
    vel = R["velocity"]
    if vel["enabled"] and signals["velocity"] >= vel["max_payments"]:
        _rule(reasons, indicators, escalate, "VELOCITY", vel["action"], f"{signals['velocity']} payments within {vel['window_minutes']} minutes (rule ≥ {vel['max_payments']})")
    kyc = R["kyc_not_verified"]
    if kyc["enabled"] and kyc_status != "VERIFIED":
        _rule(reasons, indicators, escalate, "KYC_NOT_VERIFIED", kyc["action"], f"Sender KYC status is {kyc_status}")
    bd = R["balance_drain"]
    if bd["enabled"] and amount >= bd["min_amount"] and available_balance > 0 and amount / available_balance >= bd["ratio"]:
        _rule(reasons, indicators, escalate, "BALANCE_DRAIN", bd["action"], f"Payment uses {amount / available_balance:.0%} of available balance")

    return _result(action, source if action != "APPROVE" else "POLICY", category, reasons, indicators, fusion, policy, signals)


def _rule(reasons, indicators, escalate, code, action, text):
    escalate(action, "RULE", "POLICY_RULE")
    reasons.append({"code": code, "source": "RULE", "text": text, "action": action})
    indicators.append({"code": code, "source": "RULE", "text": text})


def _result(action, source, category, reasons, indicators, fusion, policy, signals) -> dict[str, Any]:
    rule_hits = [r["code"] for r in reasons if r["source"] == "RULE"]
    model_flag = any(r["source"] == "MODEL" for r in reasons)
    n_ind = len(rule_hits) + (1 if model_flag else 0) + (1 if fusion.get("state") != "complete" else 0)
    # Severity is a triage label for the alert, not a statement of guilt.
    if action == "DECLINE" and category == "FRAUD_RISK" or (fusion.get("level") == "CRITICAL"):
        severity = "CRITICAL"
    elif action == "HOLD" and n_ind >= 3:
        severity = "CRITICAL"
    elif action == "HOLD":
        severity = "HIGH"
    elif action == "REQUIRE_REVIEW" and (model_flag or n_ind >= 2):
        severity = "MEDIUM"
    elif action == "REQUIRE_REVIEW":
        severity = "LOW"
    else:
        severity = None
    fraud_related = action in ("REQUIRE_REVIEW", "HOLD") or (action == "DECLINE" and category == "FRAUD_RISK")
    customer_codes = [r["code"] for r in reasons if r["code"] in CUSTOMER_TEXT]
    return {"decision": action, "decision_source": source, "reason_category": category, "reasons": reasons, "indicators": indicators,
            "rule_hits": rule_hits, "severity": severity, "alert_required": fraud_related, "customer_codes": customer_codes,
            "policy_version": policy.get("version"), "thresholds": policy["thresholds"], "fallback": policy["fallback_when_fusion_unavailable"]}


def customer_message(decision: str, category: str | None, codes: list[str]) -> str:
    reasons = [CUSTOMER_TEXT[c] for c in codes if c in CUSTOMER_TEXT]
    why = (" because " + " and ".join(reasons[:2])) if reasons else ""
    if decision == "APPROVE":
        return "Your payment was completed successfully."
    if decision == "REQUIRE_REVIEW":
        return f"For your security, we're reviewing this payment{why}. Your money has not left your account and you'll be notified shortly."
    if decision == "HOLD":
        return f"This payment has been placed on hold{why}. The amount is reserved in your account and will be released or returned once our team completes a check."
    if decision == "DECLINE" and category == "POLICY_LIMIT":
        return f"This payment was declined because {reasons[0] if reasons else 'it exceeds your limits'}. No money was moved."
    if decision == "DECLINE":
        return "This payment was declined by our security checks. No money was moved. If this was you, please contact support."
    return "We couldn't complete this payment due to a technical problem. No money was moved - please try again."
