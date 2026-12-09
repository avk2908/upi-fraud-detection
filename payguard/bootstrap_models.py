"""Train demo models on PaySim-schema surrogate data using the *research* code.

    python -m payguard.bootstrap_models

Writes only to ``models/surrogate`` and ``outputs/surrogate`` - it never touches
``models/*.pkl`` or ``results/`` (the genuine research artifacts). When real
artifacts exist in ``models/`` (after ``python train_pipeline.py`` on the PaySim
CSV) PAYGUARD loads those instead and this surrogate is ignored.
"""
from __future__ import annotations

import json
import random
import sys
import time
from datetime import datetime, timezone

import joblib
import numpy as np
import pandas as pd
import torch
from sklearn.model_selection import train_test_split
from sklearn.preprocessing import StandardScaler

from payguard.paths import OUTPUTS, SURROGATE_DIR
from payguard import surrogate_data

SEED = 42
SEQ_LEN = 5
HGNN_EPOCHS, HGNN_LR, HGNN_WD = 60, 3e-3, 1e-3
FED_ROUNDS, FED_LOCAL_EPOCHS = 5, 6   # research run: 5 rounds x 1 local epoch (too short to learn on this data)
SEQ_FEATURES = ["amount", "type_enc", "orig_balance_error", "dest_balance_error", "amount_deviation", "txn_gap"]


def main(nrows: int = 12_000) -> None:
    from src.preprocess import load_and_engineer, get_feature_cols, get_model_matrix
    from src.behavioral_engine import train_behavioral_engine
    from src.federated_lstm import train_federated_lstm
    from src.hetero_gnn_model import build_hetero_graph, train_hetero_gnn, predict_transaction_scores
    from src.risk_fusion import fuse_risk_scores
    from src.evaluation import evaluate_scores, best_f1_threshold
    from train_pipeline import make_sequences

    random.seed(SEED); np.random.seed(SEED); torch.manual_seed(SEED)
    SURROGATE_DIR.mkdir(parents=True, exist_ok=True)
    data_dir = OUTPUTS / "surrogate"
    data_dir.mkdir(parents=True, exist_ok=True)
    csv = data_dir / "paysim_surrogate.csv"
    surrogate_data.generate(nrows, SEED).to_csv(csv, index=False)

    df = load_and_engineer(str(csv), nrows=nrows)
    feats = get_feature_cols()
    from payguard.features import TYPES
    # live feature engineering encodes types alphabetically over all five PaySim types
    assert sorted(df["type"].unique()) == sorted(TYPES), "surrogate data must contain all five PaySim transaction types"
    train_idx, rem = train_test_split(np.arange(len(df)), test_size=0.30, random_state=SEED, stratify=df["isFraud"].values)
    val_idx, test_idx = train_test_split(rem, test_size=0.50, random_state=SEED, stratify=df["isFraud"].iloc[rem].values)
    train_idx, val_idx, test_idx = (np.sort(x) for x in (train_idx, val_idx, test_idx))
    X = get_model_matrix(df)
    y = df["isFraud"].values

    xgb_model, iso, *_ = train_behavioral_engine(df, train_idx=train_idx, test_idx=test_idx, val_idx=val_idx, model_dir=str(SURROGATE_DIR))
    scaler = joblib.load(SURROGATE_DIR / "iso_scaler.pkl")
    xs_val, xs_test = (xgb_model.predict_proba(X.iloc[i])[:, 1] for i in (val_idx, test_idx))
    is_val, is_test = (scaler.transform((-iso.score_samples(X.iloc[i])).reshape(-1, 1))[:, 0] for i in (val_idx, test_idx))

    # LSTM (FedAvg) - identical sequence construction as train_pipeline.py
    X_seq, y_seq, seq_ids = make_sequences(df, SEQ_FEATURES, SEQ_LEN)
    ids = {n: set(df.iloc[i]["txn_id"].tolist()) for n, i in (("train", train_idx), ("val", val_idx), ("test", test_idx))}
    masks = {n: np.array([i in s for i in seq_ids]) for n, s in ids.items()}
    seq_scaler = StandardScaler().fit(X_seq[masks["train"]].reshape(-1, 6))
    def sc(a): return seq_scaler.transform(a.reshape(-1, 6)).reshape(a.shape).astype(np.float32)
    Xtr, Xva, Xte = sc(X_seq[masks["train"]]), sc(X_seq[masks["val"]]), sc(X_seq[masks["test"]])
    joblib.dump(seq_scaler, SURROGATE_DIR / "lstm_sequence_scaler.pkl")
    fed, _, fed_hist, total_up = train_federated_lstm(Xtr, y_seq[masks["train"]], input_dim=6, n_clients=3, rounds=FED_ROUNDS, local_epochs=FED_LOCAL_EPOCHS, alpha=0.30, seed=SEED)
    fed.eval()
    with torch.no_grad():
        lv = torch.sigmoid(fed(torch.tensor(Xva))).numpy(); lt = torch.sigmoid(fed(torch.tensor(Xte))).numpy()
    def to_rows(idx, key_ids, scores):
        return df.iloc[idx]["txn_id"].map(pd.Series(scores, index=key_ids)).fillna(0.0).to_numpy()
    ls_val = to_rows(val_idx, seq_ids[masks["val"]], lv); ls_test = to_rows(test_idx, seq_ids[masks["test"]], lt)
    torch.save(fed.state_dict(), SURROGATE_DIR / "lstm_federated.pt")

    graph, _ = build_hetero_graph(df, feats)
    # more epochs / larger step than the research config (30 / 1e-3), which under-fits on this graph
    hgnn, graph = train_hetero_gnn(graph, train_idx=train_idx, epochs=HGNN_EPOCHS, lr=HGNN_LR, weight_decay=HGNN_WD, seed=SEED)
    g_all = predict_transaction_scores(hgnn, graph)
    torch.save(hgnn.state_dict(), SURROGATE_DIR / "hgnn_model.pt")

    fused_val = fuse_risk_scores(xs_val, is_val, ls_val, g_all[val_idx])
    fused_test = fuse_risk_scores(xs_test, is_test, ls_test, g_all[test_idx])
    thr = best_f1_threshold(y[val_idx], fused_val)
    (SURROGATE_DIR / "thresholds.json").write_text(json.dumps({"decision_threshold": thr, "selection_split": "validation (surrogate)", "risk_levels": {"medium": 0.35, "high": 0.65, "critical": 0.90}}, indent=2))
    ev = {
        "provenance": "surrogate",
        "warning": "Evaluated on PaySim-schema SURROGATE data. Not comparable to, and not a substitute for, the PaySim research results in results/.",
        "rows": len(df), "fraud_rows": int(y.sum()), "test_positive": int(y[test_idx].sum()), "threshold": thr,
        "models": {
            "XGBoost": evaluate_scores(y[test_idx], xs_test, best_f1_threshold(y[val_idx], xs_val), "XGBoost"),
            "Isolation Forest": evaluate_scores(y[test_idx], is_test, best_f1_threshold(y[val_idx], is_val), "Isolation Forest"),
            "LSTM (FedAvg)": evaluate_scores(y[test_idx], ls_test, best_f1_threshold(y[val_idx], ls_val), "LSTM (FedAvg)"),
            "HGNN": evaluate_scores(y[test_idx], g_all[test_idx], best_f1_threshold(y[val_idx], g_all[val_idx]), "HGNN"),
            "Fusion": evaluate_scores(y[test_idx], fused_test, thr, "Fusion"),
        },
    }
    (SURROGATE_DIR / "surrogate_eval.json").write_text(json.dumps(ev, indent=2, default=float))
    (SURROGATE_DIR / "manifest.json").write_text(json.dumps({
        "provenance": "surrogate", "trained_at_utc": datetime.now(timezone.utc).isoformat(), "seed": SEED, "rows": len(df),
        "feature_version": "paysim_features_v1_18", "note": "Trained with src/ research code on a UPI-like PaySim-schema surrogate (payguard/surrogate_data.py): repeat senders, rupee-scale amounts, account-takeover fraud episodes.",
        "hgnn_training": {"epochs": HGNN_EPOCHS, "lr": HGNN_LR, "weight_decay": HGNN_WD},
        "federated_training": {"clients": 3, "rounds": FED_ROUNDS, "local_epochs": FED_LOCAL_EPOCHS, "dirichlet_alpha": 0.30},
    }, indent=2))
    print("Surrogate models written to", SURROGATE_DIR)
    print(json.dumps({k: round(v["PR-AUC"], 4) for k, v in ev["models"].items()}, indent=2))


if __name__ == "__main__":
    t = time.time(); sys.path.insert(0, ".")
    main(); print(f"done in {time.time() - t:.1f}s")
