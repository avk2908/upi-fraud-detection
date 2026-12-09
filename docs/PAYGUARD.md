# PAYGUARD – Intelligent Payment Security & Fraud Operations Platform

PAYGUARD turns the research code in `src/` into a two-sided demonstration platform that shares **one backend, one ledger and one live event stream**:

| Interface | URL (backend serving the built frontend) | Purpose |
|---|---|---|
| **PAYGUARD Pay** – customer UPI-style app | `http://localhost:8000/#/pay` | Send money, scan & pay, bank transfer, request money, PIN authentication, receipts, history, security centre, **payment simulation lab** |
| **Fraud Operations Centre** – analyst console | `http://localhost:8000/#/ops` | Command centre, live monitor, AI engine pipeline, decision engine, alerts & cases, account graph, analytics, federated lab, integrations, audit & health, **demo control** |
| **Expo split view** | `http://localhost:8000/#/expo` | Phone on the left, live backend on the right, same state |

> Everything is **synthetic and SIMULATED**. It is not connected to UPI, NPCI, any bank or any KYC provider.

---

## 1. Audit of the existing project (done before any code was written)

| Area | Finding |
|---|---|
| Frontend | React/Vite/TS single page (`frontend/legacy/`, now kept for reference). A six-page replay dashboard. |
| Backend | `backend/app.py` (FastAPI) replays PaySim rows; kept untouched. It **silently renormalises the fusion weights** over available components, which this project's requirements forbid, so PAYGUARD uses its own service (`payguard/`). |
| Database | SQLite log of scored transactions + alerts only (no accounts, balances, ledger, cases, audit). |
| Models | `src/` implements XGBoost + Isolation Forest (`behavioral_engine.py`), FedAvg-trained LSTM (`federated_lstm.py`), 2-node-type HeteroGNN (`hetero_gnn_model.py`), SHAP (`explainability.py`), fusion `0.40B+0.15A+0.25S+0.20G` (`risk_fusion.py`). FedAvg trains the LSTM only; it is not a score. |
| Feature pipeline | 18 PaySim features (`preprocess.py`); LSTM consumes 5×6 sender sequences; HGNN uses account (7) + transaction (18) features. |
| **Blocking gap** | The repo contains **no trained artifacts** (`models/*.pkl`, `*.pt` are git-ignored) and **no PaySim CSV**. Nothing could run inference. `xgboost`, `shap` and `torch_geometric` were also not installed. |
| Research results | `results/*` (PaySim, seed 42, 3 000-row test split with **12 fraud cases**). Includes unflattering truths (full fusion recall 0.33; removing the HGNN *raises* F1 0.50→0.96). Shown unaltered. |
| Inference limits | PaySim senders are almost all unique (history features weakly informed); HGNN was trained transductively on one static graph; destination balances are unobservable for external beneficiaries; component scores are uncalibrated and not comparable. All are disclosed in the UI. |

### How the missing artifacts are handled (no fake predictions)

`ModelService` loads `models/` (genuine research artifacts from `python train_pipeline.py`) **if complete**, otherwise `models/surrogate/`. The surrogate is produced by

```powershell
python -m payguard.bootstrap_models      # ~2 min, CPU
```

which runs the **same `src/` training code** on a PaySim-*schema* surrogate dataset (`payguard/surrogate_data.py`). Plain PaySim-scale data does not suit a rupee-scale demo (the first surrogate scored every demo payment ≈ 0.01), so the surrogate models a UPI-like population: repeat senders, personal rupee-scale amounts, and label-1 **account-takeover episodes** (new payee/mule, amount far above the sender's norm, account drain, rapid bursts). The demo LSTM is trained for 5 rounds × 6 local epochs and the HGNN for 60 epochs (the research 5×1 / 30-epoch recipe under-fits here); both are recorded in `models/surrogate/manifest.json`. It writes only to `models/surrogate/` and `outputs/surrogate/` – it never touches `results/` or `models/*.pkl`. The UI shows `Models: surrogate` everywhere it matters, and the surrogate's own test metrics are shown separately from the real PaySim results. To use the research artifacts, put the CSV in `data/` and run `python train_pipeline.py` (note: that rewrites `results/`).

If any component cannot score a payment it is shown **UNAVAILABLE with the reason**; no random or substituted value is ever used. Fusion is then **UNAVAILABLE** (weights are *not* renormalised) and the payment is routed by an explicit, configurable fallback policy (default `REQUIRE_REVIEW`).

---

## 2. Run it

```powershell
pip install -r requirements.txt            # + xgboost, shap, torch-geometric already listed
python -m payguard.bootstrap_models        # once, unless models/ already holds trained artifacts
cd frontend; npm install; npm run build; cd ..
python -m uvicorn payguard.api:app --port 8000
```

Open `http://localhost:8000`. First start takes ~1 min (torch / PyG / SHAP imports). For frontend development use `npm run dev` (Vite proxy on 5173 → API on 8000). Set `PAYGUARD_DB=...` to place the SQLite file elsewhere (default `outputs/payguard.sqlite3`; avoid cloud-synced folders for speed).

Demo PIN for every synthetic customer: **1234**.

---

## 3. Architecture

```
 PAYGUARD Pay (React)  ─┐                                   ┌─►  Fraud Operations Centre (React)
                        ├── REST + WebSocket /ws/events ────┤
 Demo control / batches ─┘            FastAPI                └─► Expo split view
                                         │
                      ┌──────────────────┴───────────────────┐
                      │  Platform (payguard/service.py)      │  orchestrates the 18-step lifecycle
                      └──┬────────┬─────────┬────────┬───────┘
         Ports (adapters.py, SIMULATED implementations only)
   UPI gateway · Core banking · Fraud detection · KYC · Notification · Case management
                      │              │
              ModelService (ml.py)   Policy engine (policy.py) ── separate from risk
        XGB · IF · LSTM · HGNN · SHAP · fusion   limits · rules · fallback
                      │
        SQLite (db.py, WAL): accounts, ledger, transactions, idempotency, alerts, cases,
        decisions, notifications, adapters+logs, append-only audit
```

### Payment lifecycle → code (`Platform._run`)

1. Customer initiates → `POST /api/pay/payments` (202).
2. Simulated PIN authentication → `Platform.verify_pin` (audited, lock-out after 5 failures).
3. Request reaches backend → `submit_payment`.
4. Gateway adapter validates (VPA format, amount, self-payment).
5. Core-banking adapter checks sender/recipient; KYC adapter checks status.
6. **Available balance** (`balance − held`) verified – insufficient funds is an *account-validation decline*, never a fraud decision.
7. **Idempotency**: `(sender, key)` unique with a request hash; same key+payload returns the original transaction (`duplicate:true`), same key + different payload → 409.
8. Feature engineering from the shared transaction store (strictly prior events).
9. Four models infer (each may report `unavailable`).
10. Fusion computed only if all four are valid.
11. Policy engine: per-payment/daily limits → model thresholds → business rules → fallback.
12. APPROVE / REQUIRE_REVIEW / HOLD / DECLINE / FAILED.
13. Approved → gateway authorisation → simulated settlement.
14. `BEGIN IMMEDIATE` transaction debits sender, credits receiver, releases hold, writes ledger + audit rows + transaction status **atomically**.
15. Alert (+ auto case for HIGH/CRITICAL) via case-management adapter.
16. Notification adapter writes a simulated push/SMS to the customer app.
17. Every step appends to the audit table (`UPDATE`/`DELETE` rejected by trigger).
18. Analytics are queries over stored rows – they update automatically.

Money rules enforced in `payguard/ledger.py`: declined/failed never change balances; hold ≠ settlement (hold only raises `held`); a transaction cannot settle twice; balances cannot go negative (CHECK constraints + guarded `UPDATE`s).

### Risk vs. decision

The **risk engine** outputs scores, a fused score and SHAP. The **policy engine** (editable in *Decision Engine*) decides the action from: model thresholds (defaults mirror `models/thresholds.json` levels: review 0.35 / hold 0.65 / decline 0.90), limits, balance, and rules (high value vs. history, new beneficiary + high value, velocity, KYC, balance drain). Rules and model are labelled separately (`decision_source`: MODEL / RULE / LIMIT / FALLBACK / VALIDATION / ANALYST). Fusion weights are **locked** and displayed read-only.

### Scenarios (customer *Simulate* tab and *Demo Control*)

They are **test conditions**, not fraud labels. Only requests are built (`payguard/scenarios.py`); outcomes come from the models + policy. Normal · High value · New beneficiary · Rapid (5 payments) · Unusual behaviour · Suspicious combined (2 quick payments then a near-full-balance transfer to a new external VPA) · Insufficient balance · Duplicate request. Deterministic for a given seed.

---

## 4. Suggested 10-step expo script

1. `#/expo` (or two windows). In the phone pick a customer (PIN 1234).
2. Make a normal ₹500 payment (Send Money → contact → ₹500).
3. Watch the **AI Engine** page: stages light up from real backend events; the row appears in the **Live Monitor**.
4. In the phone: **Simulate → Suspicious combined activity** (or a large payment to a new beneficiary).
5. Backend: four model outputs, fusion arithmetic, policy decision.
6. The payment lands **ON HOLD** / **UNDER REVIEW** (funds reserved, not settled) in the high-risk lane; the phone explains why in plain language.
7. **Alerts & Cases** → open the alert / case.
8. Open the transaction → **SHAP** attribution.
9. **Accounts** → profile, beneficiaries, Account–Transaction graph.
10. Resolve the case (e.g. *False positive → approve*); the phone shows the payment completing; open **Audit** and **Analytics** to show the trail.

*Demo Control* resets the environment (new run ID, seeded), generates seeded batches, pauses/resumes, changes replay speed and the stage dwell, injects connector failures (Integrations → “Fail next call”) and clears data only after typing `CLEAR DEMO DATA`.

---

## 5. Honest limitations (also shown in the UI)

* Models are trained on PaySim or the labelled PaySim-schema surrogate – not UPI data. PaySim has almost no repeat senders, so behavioural-history features are weakly informed. The surrogate encodes an account-takeover pattern, so high scores on the demo scenarios show the models reacting to that learned pattern, not evidence about real fraud (its metrics are shown separately from the PaySim results).
* The HGNN is a transductively trained model scored on a rolling live graph with raw (unnormalised) account features; its output is close to binary (near 0 or 1), i.e. uncalibrated. The PaySim research run showed the same behaviour (HGNN-only threshold = 1.0).
* Component scores are not calibrated to a common scale; the fused score is a ranking signal, not a probability.
* Research metrics rest on 12 positive test cases. Live demo traffic has **no ground-truth labels**, so precision/recall cannot be computed for it; PaySim metrics and live behaviour are kept strictly separate.
* The pipeline stage dwell (default 350 ms) is a *display* pause so an audience can follow; measured model latencies are reported separately.
* The audit trail is append-only by database trigger. It is **not** cryptographically tamper-proof (no hash chain or signing).
* The federated lab replays the recorded log of a single-machine FedAvg simulation (3 non-IID synthetic clients, 5 rounds). It makes no privacy claim.
* All connectors are simulated.

## 6. Tests

```powershell
python -m pytest tests/test_payguard_lifecycle.py tests/test_payguard_api.py
```

Cover: atomic settlement, hold/release/reject, insufficient funds ≠ fraud, idempotency (including a concurrent double-submit), unavailable model → unavailable fusion → fallback, adapter outage → technical failure with unchanged balances, append-only audit, WebSocket event stream, customer view hiding model internals, CSV export, graph node types, explicit clear confirmation. (`tests/test_api.py` etc. target the legacy replay backend and need real artifacts in `models/`.)
