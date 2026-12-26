"""
Pure-NumPy Gradient Boosted Decision Tree (GBDT) Regressor for Effort Benchmark.
Zero external ML dependencies (uses only numpy + json), deterministic, fast inference (<2ms/ticket),
and supports quantile residual intervals (P10 / P90).
"""

import json
import math
from typing import Dict, Any, List, Optional, Tuple
import numpy as np


class _DecisionTreeRegressor:
    """Fast Pure-NumPy CART regression tree using histogram/quantile candidate thresholds."""

    def __init__(self, max_depth: int = 5, min_samples_leaf: int = 12, max_thresholds: int = 24):
        self.max_depth = max_depth
        self.min_samples_leaf = min_samples_leaf
        self.max_thresholds = max_thresholds
        self.tree: Optional[Dict[str, Any]] = None

    def fit(self, X: np.ndarray, y: np.ndarray) -> "_DecisionTreeRegressor":
        self.tree = self._build_node(X, y, depth=0)
        return self

    def _build_node(self, X: np.ndarray, y: np.ndarray, depth: int) -> Dict[str, Any]:
        n = len(y)
        mean_val = float(np.mean(y)) if n > 0 else 0.0
        if depth >= self.max_depth or n < 2 * self.min_samples_leaf or float(np.var(y)) < 1e-8:
            return {"leaf": True, "value": round(mean_val, 5)}

        best_gain = 0.0
        best_feat = -1
        best_thresh = 0.0
        total_sum = float(np.sum(y))
        total_sq = float(np.sum(y * y))
        parent_sse = total_sq - (total_sum * total_sum) / n

        n_features = X.shape[1]
        for j in range(n_features):
            col = X[:, j]
            uniq = np.unique(col)
            if len(uniq) <= 1:
                continue
            if len(uniq) > self.max_thresholds:
                qs = np.linspace(0.05, 0.95, self.max_thresholds)
                thresholds = np.unique(np.quantile(col, qs))
            else:
                thresholds = (uniq[:-1] + uniq[1:]) * 0.5

            for thr in thresholds:
                left_mask = col <= thr
                n_left = int(np.sum(left_mask))
                n_right = n - n_left
                if n_left < self.min_samples_leaf or n_right < self.min_samples_leaf:
                    continue
                y_left = y[left_mask]
                sum_l = float(np.sum(y_left))
                sum_r = total_sum - sum_l
                sse_split = (
                    (float(np.sum(y_left * y_left)) - (sum_l * sum_l) / n_left)
                    + ((total_sq - float(np.sum(y_left * y_left))) - (sum_r * sum_r) / n_right)
                )
                gain = parent_sse - sse_split
                if gain > best_gain:
                    best_gain = gain
                    best_feat = j
                    best_thresh = float(thr)

        if best_feat == -1 or best_gain <= 1e-7:
            return {"leaf": True, "value": round(mean_val, 5)}

        left_mask = X[:, best_feat] <= best_thresh
        return {
            "leaf": False,
            "feature": best_feat,
            "threshold": round(best_thresh, 6),
            "left": self._build_node(X[left_mask], y[left_mask], depth + 1),
            "right": self._build_node(X[~left_mask], y[~left_mask], depth + 1),
        }

    @staticmethod
    def _predict_one(node: Dict[str, Any], row: np.ndarray) -> float:
        while not node["leaf"]:
            if row[node["feature"]] <= node["threshold"]:
                node = node["left"]
            else:
                node = node["right"]
        return float(node["value"])

    def predict(self, X: np.ndarray) -> np.ndarray:
        return np.array([self._predict_one(self.tree, X[i]) for i in range(X.shape[0])], dtype=float)


class PureNumpyGBDT:
    """Gradient Boosted Decision Tree Regressor with JSON serialization."""

    def __init__(
        self,
        n_estimators: int = 80,
        learning_rate: float = 0.08,
        max_depth: int = 5,
        min_samples_leaf: int = 12,
        subsample: float = 0.85,
        seed: int = 42,
    ):
        self.n_estimators = n_estimators
        self.learning_rate = learning_rate
        self.max_depth = max_depth
        self.min_samples_leaf = min_samples_leaf
        self.subsample = subsample
        self.seed = seed
        self.base_score: float = 0.0
        self.trees: List[Dict[str, Any]] = []
        self.residual_q10: float = -5.0
        self.residual_q90: float = 5.0
        self.min_pred: float = 0.2
        self.max_pred: float = 300.0

    def fit(self, X: np.ndarray, y: np.ndarray, min_pred: float = 0.2, max_pred: float = 300.0) -> "PureNumpyGBDT":
        rng = np.random.default_rng(self.seed)
        self.min_pred = float(min_pred)
        self.max_pred = float(max_pred)
        self.base_score = float(np.mean(y))
        preds = np.full(len(y), self.base_score, dtype=float)
        self.trees = []

        n = len(y)
        sub_n = max(1, int(n * self.subsample))
        for _ in range(self.n_estimators):
            residuals = y - preds
            idx = rng.choice(n, size=sub_n, replace=False) if sub_n < n else np.arange(n)
            tree = _DecisionTreeRegressor(
                max_depth=self.max_depth,
                min_samples_leaf=self.min_samples_leaf,
            ).fit(X[idx], residuals[idx])
            update = tree.predict(X)
            preds = preds + self.learning_rate * update
            self.trees.append(tree.tree)

        final_res = y - np.clip(preds, self.min_pred, self.max_pred)
        self.residual_q10 = float(np.quantile(final_res, 0.10))
        self.residual_q90 = float(np.quantile(final_res, 0.90))
        return self

    def predict(self, X: np.ndarray) -> np.ndarray:
        preds = np.full(X.shape[0], self.base_score, dtype=float)
        for t in self.trees:
            preds += self.learning_rate * np.array(
                [_DecisionTreeRegressor._predict_one(t, X[i]) for i in range(X.shape[0])],
                dtype=float,
            )
        return np.clip(preds, self.min_pred, self.max_pred)

    def predict_one_with_interval(self, x: np.ndarray) -> Tuple[float, float, float]:
        val = float(self.predict(x.reshape(1, -1))[0])
        low = max(self.min_pred, val + self.residual_q10)
        high = min(self.max_pred, val + self.residual_q90)
        if low > val:
            low = max(self.min_pred, val * 0.85)
        if high < val:
            high = min(self.max_pred, val * 1.15)
        return round(val, 2), round(low, 2), round(high, 2)

    def to_dict(self) -> Dict[str, Any]:
        return {
            "n_estimators": self.n_estimators,
            "learning_rate": self.learning_rate,
            "max_depth": self.max_depth,
            "min_samples_leaf": self.min_samples_leaf,
            "base_score": round(self.base_score, 6),
            "residual_q10": round(self.residual_q10, 4),
            "residual_q90": round(self.residual_q90, 4),
            "min_pred": self.min_pred,
            "max_pred": self.max_pred,
            "trees": self.trees,
        }

    @classmethod
    def from_dict(cls, d: Dict[str, Any]) -> "PureNumpyGBDT":
        m = cls(
            n_estimators=int(d.get("n_estimators", len(d.get("trees", [])))),
            learning_rate=float(d.get("learning_rate", 0.08)),
            max_depth=int(d.get("max_depth", 5)),
            min_samples_leaf=int(d.get("min_samples_leaf", 12)),
        )
        m.base_score = float(d.get("base_score", 0.0))
        m.residual_q10 = float(d.get("residual_q10", -5.0))
        m.residual_q90 = float(d.get("residual_q90", 5.0))
        m.min_pred = float(d.get("min_pred", 0.2))
        m.max_pred = float(d.get("max_pred", 300.0))
        m.trees = d.get("trees", [])
        return m
