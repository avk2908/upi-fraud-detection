"""PaySim-schema *surrogate* data generator for the demo domain.

The real PaySim CSV is not shipped with this repository. When it is absent the demo is
bootstrapped with models trained on this generator. It keeps PaySim's schema, transaction
types and balance semantics (merchants carry zero balances, TRANSFER/CASH_OUT are the only
fraud channels) but, unlike PaySim, models a *UPI-like* population so the live demo is
in-distribution:

* a few hundred customers who pay a small set of regular payees repeatedly (so sender
  history, sequences and the account-transaction graph carry signal),
* amounts at rupee scale, personal to each customer,
* label-1 rows are account-takeover episodes: one to three rapid transfers to a mule account
  that is not one of the victim's regular payees, far above the victim's usual amount and
  often draining the account; mule accounts are reused across victims,
* hard negatives: occasional large legitimate payments to new payees.

This encodes a *plausible fraud pattern*, it is not evidence about real fraud. Models trained on
it are labelled ``surrogate`` throughout the product and their metrics are never mixed with the
PaySim research results.
"""
from __future__ import annotations

import numpy as np
import pandas as pd

COLS = ["step", "type", "amount", "nameOrig", "oldbalanceOrg", "newbalanceOrig", "nameDest", "oldbalanceDest", "newbalanceDest", "isFraud", "isFlaggedFraud"]


def generate(n_rows: int = 12_000, seed: int = 42, fraud_rate: float = 0.015) -> pd.DataFrame:
    rng = np.random.default_rng(seed)
    # Population sized so per-account aggregates (the HGNN's raw, unnormalised account features) are on the same
    # scale as the live demo graph: ~30 payments per customer and ~25-30 inbound payments per merchant.
    n_cust = max(50, n_rows // 30)
    n_merch = max(10, int(n_rows * 0.88 * 0.7 / 28))
    n_mule = max(10, n_cust // 10)
    cust = [f"C{100_000_000 + i}" for i in range(n_cust)]
    merch = [f"M{100_000_000 + i}" for i in range(n_merch)]
    mules = [f"C{900_000_000 + i}" for i in range(n_mule)]
    scale = np.clip(rng.lognormal(np.log(700), 0.9, n_cust), 80, 9000)
    bal = {c: float(np.clip(rng.lognormal(np.log(60_000), 0.7), scale[i] * 25, 500_000)) for i, c in enumerate(cust)}
    bal.update({m: 0.0 for m in merch})
    bal.update({m: float(rng.uniform(0, 300)) for m in mules})
    sidx = {c: i for i, c in enumerate(cust)}
    payees = {}
    for c in cust:
        k = int(rng.integers(3, 7))
        pool = []
        for _ in range(k):
            pool.append(str(rng.choice(merch)) if rng.random() < 0.7 else str(rng.choice(cust)))
        payees[c] = [p for p in dict.fromkeys(pool) if p != c] or [merch[0]]
    activity = rng.lognormal(0, 0.8, n_cust)
    activity /= activity.sum()
    steps = np.sort(rng.integers(1, 744, size=n_rows * 2))
    rows: list[tuple] = []
    si = 0

    def emit(step, typ, sender, amount, dest, label, dest_noise=True):
        amount = float(np.round(max(amount, 1.0), 2))
        old_o = bal[sender]
        new_o = old_o + amount if typ == "CASH_IN" else max(old_o - amount, 0.0)
        old_d = bal.get(dest, 0.0)
        if dest.startswith("M"):
            old_d = new_d = 0.0
        elif typ == "CASH_IN":
            old_d = new_d = 0.0
        else:
            new_d = old_d + amount if (not dest_noise or rng.random() < 0.97) else old_d
            if label == 1 and rng.random() < 0.6:
                new_d = 0.0  # funds immediately moved on from the mule
        bal[sender] = new_o
        if not dest.startswith("M") and typ != "CASH_IN":
            bal[dest] = new_d if label == 0 else float(rng.uniform(0, 300))
        rows.append((int(step), typ, amount, sender, round(old_o, 2), round(new_o, 2), dest, round(old_d, 2), round(new_d, 2), int(label), 0))

    p_episode = fraud_rate / 2.0
    while len(rows) < n_rows:
        step = steps[si]; si += 1
        if rng.random() < p_episode:  # account-takeover episode (label 1)
            victim = str(rng.choice(cust)); s = scale[sidx[victim]]
            mule = str(rng.choice(mules)); drain = rng.random() < 0.5
            for j in range(int(rng.integers(1, 4))):
                typ = "TRANSFER" if rng.random() < 0.7 else "CASH_OUT"
                amt = bal[victim] if (drain and j == 0) else min(bal[victim] * 0.9, s * rng.uniform(12, 60) if j == 0 else s * rng.uniform(5, 20))
                if amt < 1:
                    break
                emit(step, typ, victim, amt, mule, 1)
            continue
        c = cust[int(rng.choice(n_cust, p=activity))]
        s = scale[sidx[c]]
        if bal[c] < s * 6 or rng.random() < 0.03:  # salary / top-up
            emit(step, "CASH_IN", c, s * rng.uniform(15, 60), str(rng.choice(merch)), 0)
            continue
        hard_negative = rng.random() < 0.03
        if hard_negative or rng.random() < 0.12:
            dest = str(rng.choice(merch)) if (rng.random() < 0.5 and not hard_negative) else str(rng.choice(cust))
        else:
            dest = str(rng.choice(payees[c]))
        if dest == c:
            dest = merch[0]
        is_m = dest.startswith("M")
        amt = s * rng.lognormal(0, 0.5) * (0.8 if is_m else 1.6)
        if hard_negative:
            amt = s * rng.uniform(6, 15)
        elif rng.random() < 0.04:
            amt = s * rng.uniform(3, 8)
        amt = min(amt, bal[c] * 0.5)
        typ = ("DEBIT" if rng.random() < 0.02 else "PAYMENT") if is_m else ("CASH_OUT" if rng.random() < 0.1 else "TRANSFER")
        emit(step, typ, c, amt, dest, 0)
    return pd.DataFrame(rows[:n_rows], columns=COLS)
