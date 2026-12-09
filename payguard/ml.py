"""Model service: loads the research artifacts and performs REAL inference.

Rules enforced here:
  * no random / hard-coded / substituted scores;
  * a component that cannot score a transaction reports ``unavailable`` + reason;
  * fusion is the unchanged research equation R = 0.40B + 0.15A + 0.25S + 0.20G and is
    reported as ``unavailable`` (never silently renormalised) when any term is missing.
"""
from __future__ import annotations

import json
import threading
import time
from typing import Any

import numpy as np
import pandas as pd

from payguard.features import FEATURES, FEATURE_LABELS, SEQ_FEATURES
from payguard.paths import MODELS, SURROGATE_DIR

WEIGHTS = {"xgboost": 0.40, "isolation_forest": 0.15, "lstm": 0.25, "hgnn": 0.20}
SYMBOL = {"xgboost": "B", "isolation_forest": "A", "lstm": "S", "hgnn": "G"}
LABEL = {"xgboost": "XGBoost", "isolation_forest": "Isolation Forest", "lstm": "LSTM (FedAvg-trained)", "hgnn": "HGNN"}
FORMULA = "R = 0.40·B + 0.15·A + 0.25·S + 0.20·G"
REQUIRED = {"xgboost": ["xgb_model.pkl"], "isolation_forest": ["iso_forest.pkl"],
            "lstm": ["lstm_federated.pt", "lstm_sequence_scaler.pkl"], "hgnn": ["hgnn_model.pt"]}

CALIBRATION_NOTE = (
    "Component outputs are not calibrated to a common scale: XGBoost is a class-weighted probability, the Isolation "
    "Forest score is a train-set min-max scaled anomaly score, the LSTM and HGNN scores are sigmoid outputs. The research "
    "fusion sums them as implemented (weights unchanged); no extra normalisation is applied. The fused score is a ranking "
    "signal, not a probability of fraud.")
LIVE_LIMITS = [
    "Models were trained on PaySim (or the labelled PaySim-schema surrogate), not on UPI data. PaySim has almost no repeat senders, so history-based features are weakly informed.",
    "The HGNN was trained transductively on one static graph. Live scoring builds a rolling graph from stored demo transactions; its account features differ in scale from training and need online calibration.",
    "External (unregistered) beneficiaries have no observable balance; their destination balances are passed as 0, as PaySim does for merchant accounts.",
    "UPI payment channels are mapped onto PaySim types (P2P and bank transfers -> TRANSFER, merchant QR -> PAYMENT).",
]


class ModelService:
    def __init__(self) -> None:
        self.lock = threading.Lock()
        self.models: dict[str, Any] = {}
        self.status: dict[str, dict[str, Any]] = {}
        self.provenance = "none"
        self.artifact_dir: str | None = None
        self.threshold = 0.5
        self.levels = {"medium": 0.35, "high": 0.65, "critical": 0.9}
        self.manifest: dict[str, Any] = {}
        self._explainer = None
        self.load()

    # ---- loading -----------------------------------------------------------------
    def _choose_dir(self):
        def complete(d):
            return all((d / f).exists() for fs in REQUIRED.values() for f in fs) and (d / "iso_scaler.pkl").exists()
        if complete(MODELS):
            return MODELS, "research"
        if complete(SURROGATE_DIR):
            return SURROGATE_DIR, "surrogate"
        return (MODELS if (MODELS / "xgb_model.pkl").exists() else SURROGATE_DIR), "partial"

    def load(self) -> None:
        import joblib
        self.models.clear()
        directory, self.provenance = self._choose_dir()
        self.artifact_dir = str(directory)
        for name in ("manifest.json", "metadata.json"):
            if (directory / name).exists():
                self.manifest = json.loads((directory / name).read_text(encoding="utf-8")); break
        for tpath in (directory / "thresholds.json", MODELS / "thresholds.json"):
            if tpath.exists():
                cfg = json.loads(tpath.read_text(encoding="utf-8"))
                self.threshold = float(cfg.get("decision_threshold", 0.5)); self.levels.update(cfg.get("risk_levels", {})); break

        def mark(key, state, reason=None):
            self.status[key] = {"state": state, "reason": reason, "provenance": self.provenance, "artifacts": REQUIRED[key]}

        for key, loader in (("xgboost", self._load_xgb), ("isolation_forest", self._load_iso), ("lstm", self._load_lstm), ("hgnn", self._load_hgnn)):
            missing = [f for f in REQUIRED[key] + (["iso_scaler.pkl"] if key == "isolation_forest" else []) if not (directory / f).exists()]
            if missing:
                mark(key, "unavailable", f"trained artifact missing: {', '.join(missing)} (run `python -m payguard.bootstrap_models` or `python train_pipeline.py`)")
                continue
            try:
                loader(directory, joblib)
                mark(key, "ready")
            except Exception as exc:  # noqa: BLE001
                mark(key, "unavailable", f"{type(exc).__name__}: {exc}")
        # SHAP
        try:
            import shap
            if "xgboost" in self.models:
                self._explainer = shap.TreeExplainer(self.models["xgboost"])
            self.status["shap"] = {"state": "ready" if self._explainer else "unavailable", "reason": None if self._explainer else "XGBoost model unavailable", "provenance": self.provenance}
        except Exception as exc:  # noqa: BLE001
            self.status["shap"] = {"state": "unavailable", "reason": f"{type(exc).__name__}: {exc}", "provenance": self.provenance}

    def _load_xgb(self, d, joblib): self.models["xgboost"] = joblib.load(d / "xgb_model.pkl")

    def _load_iso(self, d, joblib):
        self.models["isolation_forest"] = joblib.load(d / "iso_forest.pkl")
        self.models["iso_scaler"] = joblib.load(d / "iso_scaler.pkl")

    def _load_lstm(self, d, joblib):
        import torch
        from src.federated_lstm import LSTMClassifier
        m = LSTMClassifier(len(SEQ_FEATURES)).cpu().eval()
        m.load_state_dict(torch.load(d / "lstm_federated.pt", map_location="cpu", weights_only=True))
        self.models["lstm"], self.models["lstm_scaler"] = m, joblib.load(d / "lstm_sequence_scaler.pkl")

    def _load_hgnn(self, d, joblib):
        import torch
        from src.hetero_gnn_model import PaySimHeteroGNN
        m = PaySimHeteroGNN(tx_dim=len(FEATURES), account_dim=7).cpu().eval()
        m.load_state_dict(torch.load(d / "hgnn_model.pt", map_location="cpu", weights_only=True))
        self.models["hgnn"] = m

    # ---- inference ---------------------------------------------------------------
    @staticmethod
    def _row(features: dict[str, float]) -> pd.DataFrame:
        return pd.DataFrame([[float(features[k]) for k in FEATURES]], columns=FEATURES)

    def _unavailable(self, key: str, reason: str | None = None, started: float | None = None) -> dict[str, Any]:
        return {"state": "unavailable", "score": None, "reason": reason or self.status.get(key, {}).get("reason") or "model not loaded",
                "latency_ms": (time.perf_counter() - started) * 1000 if started else 0.0}

    def run(self, key: str, features: dict[str, float], sequence: list[list[float]] | None = None,
            graph_events: list[dict[str, Any]] | None = None) -> dict[str, Any]:
        started = time.perf_counter()
        if self.status.get(key, {}).get("state") != "ready":
            return self._unavailable(key, started=started)
        try:
            with self.lock:
                if key == "xgboost":
                    score = float(self.models["xgboost"].predict_proba(self._row(features))[0, 1]); note = None
                elif key == "isolation_forest":
                    raw = np.asarray([[-float(self.models["isolation_forest"].score_samples(self._row(features))[0])]])
                    score = float(self.models["iso_scaler"].transform(raw)[0, 0]); note = f"raw anomaly {raw[0, 0]:.4f}, train-fitted min-max scaling"
                elif key == "lstm":
                    import torch
                    seq = list(sequence or [])
                    cold = len(seq) < 5
                    padded = [seq[0]] * (5 - len(seq)) + seq  # research cold-start: repeat first event
                    scaled = self.models["lstm_scaler"].transform(np.asarray(padded, dtype=np.float32)).astype(np.float32)
                    with torch.no_grad():
                        score = float(torch.sigmoid(self.models["lstm"](torch.tensor(scaled[None]))).item())
                    note = f"cold-start: {len(seq)}/5 sender events, first event repeated (research protocol)" if cold else "full 5-event sender sequence"
                elif key == "hgnn":
                    from src.hetero_gnn_model import build_hetero_graph, predict_transaction_scores
                    if not graph_events:
                        raise ValueError("no graph context available")
                    frame = pd.DataFrame([{**e["features"], "nameOrig": e["nameOrig"], "nameDest": e["nameDest"], "isFraud": 0} for e in graph_events])
                    graph, _ = build_hetero_graph(frame, FEATURES)
                    score = float(predict_transaction_scores(self.models["hgnn"], graph)[-1])
                    n_acc = len(set(frame["nameOrig"]) | set(frame["nameDest"]))
                    note = (f"rolling Account-Transaction graph: {n_acc} account nodes, {len(frame)} transaction nodes; "
                            "model trained transductively - live graph is uncalibrated")
                else:
                    raise KeyError(key)
            if not np.isfinite(score):
                raise ValueError("non-finite model output")
            return {"state": "complete", "score": score, "reason": None, "note": note, "latency_ms": (time.perf_counter() - started) * 1000}
        except Exception as exc:  # noqa: BLE001
            return self._unavailable(key, f"inference failed: {type(exc).__name__}: {exc}", started)

    def explain(self, features: dict[str, float]) -> dict[str, Any]:
        started = time.perf_counter()
        if self._explainer is None:
            return {"state": "unavailable", "reason": self.status.get("shap", {}).get("reason"), "items": [], "latency_ms": 0.0}
        try:
            with self.lock:
                exp = self._explainer(self._row(features))
            vals = np.asarray(exp.values).reshape(-1, len(FEATURES))[0]
            base = float(np.asarray(exp.base_values).reshape(-1)[0])
            items = [{"feature": FEATURES[i], "label": FEATURE_LABELS[FEATURES[i]], "value": float(features[FEATURES[i]]), "contribution": float(vals[i]),
                      "direction": "increases" if vals[i] > 0 else "decreases"} for i in np.argsort(-np.abs(vals))]
            return {"state": "complete", "items": items, "base_value": base, "space": "XGBoost log-odds margin", "latency_ms": (time.perf_counter() - started) * 1000}
        except Exception as exc:  # noqa: BLE001
            return {"state": "unavailable", "reason": f"{type(exc).__name__}: {exc}", "items": [], "latency_ms": (time.perf_counter() - started) * 1000}

    # ---- fusion ------------------------------------------------------------------
    def level_for(self, risk: float) -> str:
        lv = self.levels
        if risk >= lv["critical"]: return "CRITICAL"
        if risk >= max(self.threshold, lv["high"]): return "HIGH"
        if risk >= lv["medium"]: return "MEDIUM"
        return "LOW"

    def fuse(self, components: dict[str, dict[str, Any]]) -> dict[str, Any]:
        missing = [k for k in WEIGHTS if components.get(k, {}).get("state") != "complete"]
        base = {"formula": FORMULA, "weights": WEIGHTS, "calibration_note": CALIBRATION_NOTE}
        if missing:
            return {**base, "state": "unavailable", "score": None, "level": None, "contributions": {},
                    "reason": "Fusion requires all four components; unavailable: " + ", ".join(f"{LABEL[k]} ({components.get(k, {}).get('reason', 'not run')})" for k in missing)}
        contrib = {k: WEIGHTS[k] * components[k]["score"] for k in WEIGHTS}
        risk = float(sum(contrib.values()))
        return {**base, "state": "complete", "score": risk, "level": self.level_for(risk), "contributions": contrib, "reason": None,
                "decision_threshold_research": self.threshold}

    def describe(self) -> dict[str, Any]:
        limits = list(LIVE_LIMITS)
        if self.provenance == "surrogate":
            limits.insert(0, "These are SURROGATE models trained on synthetic UPI-like data that encodes an account-takeover pattern (new payee, amount far above the sender's norm, "
                             "account drain, rapid bursts). They react to that learned pattern; their scores are not evidence about real fraud and must not be compared with the PaySim research results.")
        return {"provenance": self.provenance, "artifact_dir": self.artifact_dir, "models": self.status, "weights": WEIGHTS,
                "formula": FORMULA, "threshold": self.threshold, "levels": self.levels, "manifest": self.manifest,
                "calibration_note": CALIBRATION_NOTE, "limitations": limits}
