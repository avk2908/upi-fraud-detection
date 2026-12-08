"""PaySim-schema *surrogate* data generator.

The real PaySim CSV is not shipped with this repository. When it is absent the
demo can still be bootstrapped with models trained on this generator. It copies
PaySim's published structure (schema, type mix, amount scales, the
"drain the account via TRANSFER/CASH_OUT" fraud signature, merchants with zero
balances, almost-unique senders). It is NOT PaySim and models trained on it are
labelled ``surrogate`` everywhere in the product.
"""
from __future__ import annotations

import numpy as np
import pandas as pd

TYPE_P = {"CASH_OUT": 0.35, "PAYMENT": 0.34, "CASH_IN": 0.22, "TRANSFER": 0.08, "DEBIT": 0.01}
AMOUNT_MEDIAN = {"CASH_OUT": 110_000, "PAYMENT": 9_000, "CASH_IN": 130_000, "TRANSFER": 330_000, "DEBIT": 5_500}
AMOUNT_SIGMA = {"CASH_OUT": 1.2, "PAYMENT": 1.1, "CASH_IN": 1.1, "TRANSFER": 1.3, "DEBIT": 1.0}


def generate(n_rows: int = 20_000, seed: int = 42, fraud_rate: float = 0.006) -> pd.DataFrame:
    rng = np.random.default_rng(seed)
    types = rng.choice(list(TYPE_P), size=n_rows, p=list(TYPE_P.values()))
    step = np.sort(rng.integers(1, 744, size=n_rows))
    # PaySim senders are almost all unique; keep a small repeat pool so that
    # sequence features are not degenerate (documented limitation).
    repeat_pool = np.array([f"C{rng.integers(10**8, 10**9)}" for _ in range(300)])
    uniq = np.array([f"C{rng.integers(10**8, 10**9)}" for _ in range(n_rows)])
    use_repeat = rng.random(n_rows) < 0.06
    name_orig = np.where(use_repeat, rng.choice(repeat_pool, size=n_rows), uniq)
    merchants = np.array([f"M{rng.integers(10**8, 10**9)}" for _ in range(1500)])
    customers = np.array([f"C{rng.integers(10**8, 10**9)}" for _ in range(6000)])

    rows = []
    for i in range(n_rows):
        t = str(types[i])
        amount = float(np.round(rng.lognormal(np.log(AMOUNT_MEDIAN[t]), AMOUNT_SIGMA[t]), 2))
        amount = max(amount, 1.0)
        is_fraud = 0
        if t in ("TRANSFER", "CASH_OUT") and rng.random() < fraud_rate / (TYPE_P["TRANSFER"] + TYPE_P["CASH_OUT"]):
            is_fraud = 1
            amount = float(np.round(rng.lognormal(np.log(450_000), 1.0), 2))
        if t == "CASH_IN":
            old_o = float(np.round(rng.lognormal(np.log(60_000), 1.6), 2))
            new_o = old_o + amount
        elif is_fraud:
            old_o = amount  # whole balance drained
            new_o = 0.0
        else:
            old_o = float(np.round(amount + rng.lognormal(np.log(25_000), 1.7) * (rng.random() < 0.8), 2))
            new_o = max(old_o - amount, 0.0)
        if t in ("PAYMENT", "DEBIT"):
            dest = str(rng.choice(merchants))
            old_d = new_d = 0.0
        else:
            dest = str(rng.choice(customers))
            if is_fraud:
                old_d = 0.0 if rng.random() < 0.7 else float(np.round(rng.lognormal(np.log(200_000), 1.2), 2))
                new_d = 0.0 if (t == "TRANSFER" and rng.random() < 0.65) else old_d + amount
            else:
                old_d = float(np.round(rng.lognormal(np.log(150_000), 1.8), 2)) if rng.random() < 0.55 else 0.0
                new_d = old_d + amount if rng.random() < 0.88 else old_d
        rows.append((int(step[i]), t, amount, str(name_orig[i]), old_o, new_o, dest, old_d, new_d, is_fraud, 0))
    return pd.DataFrame(rows, columns=["step", "type", "amount", "nameOrig", "oldbalanceOrg", "newbalanceOrig",
                                       "nameDest", "oldbalanceDest", "newbalanceDest", "isFraud", "isFlaggedFraud"])
