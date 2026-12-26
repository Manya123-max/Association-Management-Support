"""
Train Dual-Target Effort Benchmark Prediction Models (Human Effort + Agent Execution Time)
=========================================================================================
Reads:
  - backend/data/effort_training_dataset.jsonl (4,375 tickets)
Outputs:
  - backend/data/effort_prediction_models.json

Evaluates both models on a stratified 80/20 holdout split (by cluster_id),
prints MAE, Median AE, RMSE, WAPE, and R^2, and also checks live Jira ticket predictions.
"""

import os
import sys
import json
from collections import defaultdict
from datetime import datetime, timezone
from typing import Dict, Any, List, Tuple
import numpy as np

BACKEND_DIR = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
if BACKEND_DIR not in sys.path:
    sys.path.insert(0, BACKEND_DIR)

from app.services.prediction_feature_extractor import FEATURE_SCHEMA
from app.services.effort_gbdt_model import PureNumpyGBDT


def compute_metrics(y_true: np.ndarray, y_pred: np.ndarray) -> Dict[str, float]:
    err = np.abs(y_true - y_pred)
    mae = float(np.mean(err))
    med_ae = float(np.median(err))
    rmse = float(np.sqrt(np.mean((y_true - y_pred) ** 2)))
    denom = float(np.sum(np.abs(y_true)))
    wape = float(np.sum(err) / denom) if denom > 0 else 0.0
    ss_res = float(np.sum((y_true - y_pred) ** 2))
    ss_tot = float(np.sum((y_true - np.mean(y_true)) ** 2))
    r2 = 1.0 - (ss_res / ss_tot) if ss_tot > 0 else 0.0
    return {
        "mae": round(mae, 3),
        "median_ae": round(med_ae, 3),
        "rmse": round(rmse, 3),
        "wape": round(wape, 4),
        "r2": round(r2, 4),
    }


def stratified_split(rows: List[Dict[str, Any]], test_ratio: float = 0.2, seed: int = 42) -> Tuple[List[int], List[int]]:
    rng = np.random.default_rng(seed)
    by_cluster = defaultdict(list)
    for idx, r in enumerate(rows):
        by_cluster[int(r.get("cluster_id", 1))].append(idx)
    train_idx, test_idx = [], []
    for cid, idxs in sorted(by_cluster.items()):
        idxs_arr = np.array(idxs, dtype=int)
        rng.shuffle(idxs_arr)
        n_test = max(1, int(round(len(idxs_arr) * test_ratio)))
        test_idx.extend(idxs_arr[:n_test].tolist())
        train_idx.extend(idxs_arr[n_test:].tolist())
    return train_idx, test_idx


def main():
    dataset_path = os.path.join(BACKEND_DIR, "data", "effort_training_dataset.jsonl")
    out_model_path = os.path.join(BACKEND_DIR, "data", "effort_prediction_models.json")

    rows = [json.loads(line) for line in open(dataset_path, "r", encoding="utf-8") if line.strip()]
    print(f"Loaded {len(rows)} training rows from {dataset_path}")

    X = np.array([[float(r.get(f, 0.0)) for f in FEATURE_SCHEMA] for r in rows], dtype=float)
    y_human = np.array([float(r["actual_human_effort_minutes"]) for r in rows], dtype=float)
    y_agent = np.array([float(r["actual_agent_execution_minutes"]) for r in rows], dtype=float)

    train_idx, test_idx = stratified_split(rows, test_ratio=0.2, seed=42)
    X_train, X_test = X[train_idx], X[test_idx]
    yh_train, yh_test = y_human[train_idx], y_human[test_idx]
    ya_train, ya_test = y_agent[train_idx], y_agent[test_idx]

    print(f"Stratified split: train={len(train_idx)}, holdout_test={len(test_idx)}")

    # Train & Evaluate Human Effort Model
    human_eval_model = PureNumpyGBDT(n_estimators=80, learning_rate=0.08, max_depth=5, min_samples_leaf=10, seed=42)
    human_eval_model.fit(X_train, yh_train, min_pred=2.5, max_pred=240.0)
    yh_pred = human_eval_model.predict(X_test)
    human_metrics = compute_metrics(yh_test, yh_pred)
    print(f"[Human Effort Model - Holdout] {human_metrics}")

    # Train & Evaluate Agent Execution Time Model
    agent_eval_model = PureNumpyGBDT(n_estimators=80, learning_rate=0.08, max_depth=5, min_samples_leaf=10, seed=43)
    agent_eval_model.fit(X_train, ya_train, min_pred=0.08, max_pred=25.0)
    ya_pred = agent_eval_model.predict(X_test)
    agent_metrics = compute_metrics(ya_test, ya_pred)
    print(f"[Agent Execution Model - Holdout] {agent_metrics}")

    # Refit final production models on 100% of dataset
    human_prod = PureNumpyGBDT(n_estimators=80, learning_rate=0.08, max_depth=5, min_samples_leaf=10, seed=42)
    human_prod.fit(X, y_human, min_pred=2.5, max_pred=240.0)

    agent_prod = PureNumpyGBDT(n_estimators=80, learning_rate=0.08, max_depth=5, min_samples_leaf=10, seed=43)
    agent_prod.fit(X, y_agent, min_pred=0.08, max_pred=25.0)

    artifact = {
        "model_version": "effort-gbdt-v1.0",
        "trained_at": datetime.now(timezone.utc).isoformat(),
        "train_samples": len(rows),
        "holdout_samples": len(test_idx),
        "feature_schema": FEATURE_SCHEMA,
        "human_effort_model": {
            **human_prod.to_dict(),
            "validation_metrics": human_metrics,
        },
        "agent_execution_model": {
            **agent_prod.to_dict(),
            "validation_metrics": agent_metrics,
        },
    }
    with open(out_model_path, "w", encoding="utf-8") as f:
        json.dump(artifact, f)
    app_data_dir = os.path.join(BACKEND_DIR, "app", "data")
    os.makedirs(app_data_dir, exist_ok=True)
    app_model_path = os.path.join(app_data_dir, "effort_prediction_models.json")
    with open(app_model_path, "w", encoding="utf-8") as f:
        json.dump(artifact, f)

    size_kb = os.path.getsize(out_model_path) / 1024.0
    print(f"Saved trained models to {out_model_path} ({size_kb:.1f} KB)")

    print("\n=== Live Jira Spot Check (Predicted vs Dataset Target) ===")
    for i, r in enumerate(rows):
        if r["source"] == "live_jira" and r["ticket_id"] in ("CRAFT-14", "CRAFT-12", "CRAFT-11", "CRAFT-9", "KAN-24", "DEEP-11"):
            hp, hl, hh = human_prod.predict_one_with_interval(X[i])
            ap, al, ah = agent_prod.predict_one_with_interval(X[i])
            print(
                f"{r['ticket_id']:8s} | Human: pred={hp:5.1f}m [{hl:.1f}-{hh:.1f}] (target={r['actual_human_effort_minutes']:5.1f}m) | "
                f"Agent: pred={ap:4.2f}m [{al:.2f}-{ah:.2f}] (target={r['actual_agent_execution_minutes']:4.2f}m)"
            )


if __name__ == "__main__":
    main()
