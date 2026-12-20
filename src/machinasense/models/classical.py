"""Multi-component classical baselines with train-only class weighting and val selection (C08)."""

from __future__ import annotations

import time
from dataclasses import dataclass, field
from typing import Any

import numpy as np
from sklearn.dummy import DummyClassifier
from sklearn.ensemble import HistGradientBoostingClassifier, RandomForestClassifier
from sklearn.linear_model import LogisticRegression
from sklearn.metrics import f1_score


def _align_probs(
    raw_probs: np.ndarray,
    fitted_classes: np.ndarray,
    legal_classes: list[str],
) -> np.ndarray:
    """Align classifier ``predict_proba`` columns onto the full legal class map order."""
    out = np.zeros((raw_probs.shape[0], len(legal_classes)), dtype=np.float64)
    idx_map = {str(c): i for i, c in enumerate(legal_classes)}
    for j, c in enumerate(fitted_classes):
        key = str(c)
        if key in idx_map:
            out[:, idx_map[key]] = raw_probs[:, j]
    row_sums = out.sum(axis=1, keepdims=True)
    row_sums = np.where(row_sums <= 1e-12, 1.0, row_sums)
    return out / row_sums


def _build_estimator(model_name: str, seed: int, param: float | int | None = None) -> Any:
    if model_name == "majority":
        return DummyClassifier(strategy="most_frequent")
    if model_name == "logistic_regression":
        c_val = float(param) if param is not None else 1.0
        return LogisticRegression(
            alpha=1.0 / c_val,
            max_iter=1000,
            class_weight="balanced",
            random_state=seed,
        )
    if model_name == "random_forest":
        n_est = int(param) if param is not None else 120
        return RandomForestClassifier(
            n_estimators=n_est,
            class_weight="balanced_subsample",
            random_state=seed,
            n_jobs=1,
        )
    if model_name == "gradient_boosting":
        max_depth = int(param) if param is not None else 4
        return HistGradientBoostingClassifier(
            max_depth=max_depth,
            max_iter=100,
            class_weight="balanced",
            random_state=seed,
        )
    raise ValueError(f"Unknown classical baseline '{model_name}'")


SEARCH_GRID: dict[str, list[float | int | None]] = {
    "majority": [None],
    "logistic_regression": [0.1, 1.0, 5.0],
    "random_forest": [80, 160],
    "gradient_boosting": [3, 5],
}


@dataclass
class MultiComponentClassicalModel:
    """Independent classical classifier per component with matched train/val selection."""

    model_name: str
    class_map: dict[str, list[str]]
    seed: int
    estimators: dict[str, Any] = field(default_factory=dict)
    selected_params: dict[str, float | int | None] = field(default_factory=dict)
    val_macro_f1: dict[str, float] = field(default_factory=dict)
    fit_time_s: float = 0.0

    def fit_select(
        self,
        X_train: np.ndarray,
        y_train: dict[str, list[str]],
        X_val: np.ndarray,
        y_val: dict[str, list[str]],
    ) -> MultiComponentClassicalModel:
        """Fit candidate hyperparameters on train ONLY; pick best per head on val macro-F1."""
        t0 = time.perf_counter()
        grid = SEARCH_GRID[self.model_name]
        for comp in self.class_map:
            yt = np.asarray(y_train[comp], dtype=str)
            yv = np.asarray(y_val[comp], dtype=str)
            unique_train = np.unique(yt)
            best_est = None
            best_param = grid[0]
            best_f1 = -1.0

            if unique_train.size < 2:
                # Single-class edge case in small fixtures: fall back safely to DummyClassifier
                est = DummyClassifier(strategy="most_frequent")
                est.fit(X_train, yt)
                best_est = est
                preds = est.predict(X_val)
                best_f1 = float(f1_score(yv, preds, average="macro", zero_division=0))
            else:
                for p in grid:
                    est = _build_estimator(self.model_name, self.seed, p)
                    est.fit(X_train, yt)
                    preds = est.predict(X_val)
                    score = float(f1_score(yv, preds, average="macro", zero_division=0))
                    if score > best_f1:
                        best_f1 = score
                        best_est = est
                        best_param = p
            assert best_est is not None
            self.estimators[comp] = best_est
            self.selected_params[comp] = best_param
            self.val_macro_f1[comp] = best_f1
        self.fit_time_s = float(time.perf_counter() - t0)
        return self

    def predict_proba(self, X: np.ndarray) -> dict[str, np.ndarray]:
        out: dict[str, np.ndarray] = {}
        for comp, legal_classes in self.class_map.items():
            est = self.estimators[comp]
            raw = est.predict_proba(X)
            out[comp] = _align_probs(raw, est.classes_, legal_classes)
        return out

    def predict(self, X: np.ndarray) -> dict[str, list[str]]:
        probs = self.predict_proba(X)
        return {
            comp: [self.class_map[comp][int(idx)] for idx in np.argmax(p, axis=1)]
            for comp, p in probs.items()
        }
