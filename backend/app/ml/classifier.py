"""Relevance classifier trained on YOUR labels ("relevant" / "not relevant").

- Features: the scorer's component scores and a few counts (explainable).
- Model: scikit-learn LogisticRegression (balanced classes, standardised).
- Evaluation: stratified k-fold cross-validation, compared against the plain
  rule-based score on the same labels. Nothing is called "trained" until
  this has actually run on real labels.
"""
from __future__ import annotations

from dataclasses import dataclass

import numpy as np
from sklearn.linear_model import LogisticRegression
from sklearn.metrics import (accuracy_score, f1_score, precision_score, recall_score,
                             roc_auc_score)
from sklearn.model_selection import StratifiedKFold, cross_val_predict
from sklearn.pipeline import make_pipeline
from sklearn.preprocessing import StandardScaler

FEATURES = ["role", "semantic", "skills", "experience", "location",
            "role_cosine", "semantic_cosine", "n_matched_skills", "n_missing_skills",
            "salary_below_minimum"]
MIN_LABELS = 30
MIN_PER_CLASS = 10
ALGORITHM = "logistic_regression"
RULES_RELEVANT_AT = 45.0   # rule score >= Moderate counts as "relevant"


class NotEnoughLabels(ValueError):
    pass


def features_from_match(components: dict, details: dict, n_matched: int,
                        n_missing: int) -> list[float]:
    return [
        components["role"], components["semantic"], components["skills"],
        components["experience"], components["location"],
        details["role"]["cosine"], details["semantic"]["cosine"],
        float(n_matched), float(n_missing),
        1.0 if details.get("salary") == "below_minimum" else 0.0,
    ]


@dataclass
class TrainingReport:
    model: object
    metrics: dict
    n_samples: int
    n_relevant: int
    beats_rules: bool


def _metrics(y, pred, prob=None) -> dict:
    out = {
        "accuracy": round(accuracy_score(y, pred), 3),
        "precision": round(precision_score(y, pred, zero_division=0), 3),
        "recall": round(recall_score(y, pred, zero_division=0), 3),
        "f1": round(f1_score(y, pred, zero_division=0), 3),
    }
    if prob is not None:
        out["roc_auc"] = round(roc_auc_score(y, prob), 3)
    return out


def train(X: np.ndarray, y: np.ndarray, rule_scores: np.ndarray) -> TrainingReport:
    n, n_pos = len(y), int(y.sum())
    if n < MIN_LABELS or n_pos < MIN_PER_CLASS or n - n_pos < MIN_PER_CLASS:
        raise NotEnoughLabels(
            f"Need at least {MIN_LABELS} labelled jobs with {MIN_PER_CLASS}+ of each kind "
            f"(have {n}: {n_pos} relevant, {n - n_pos} not relevant). "
            "About 200 gives much more reliable results.")

    def make():
        return make_pipeline(StandardScaler(),
                             LogisticRegression(class_weight="balanced", max_iter=1000))

    folds = StratifiedKFold(n_splits=min(5, n_pos, n - n_pos), shuffle=True, random_state=42)
    prob = cross_val_predict(make(), X, y, cv=folds, method="predict_proba")[:, 1]
    model_m = _metrics(y, (prob >= 0.5).astype(int), prob)
    rules_m = _metrics(y, (rule_scores >= RULES_RELEVANT_AT).astype(int), rule_scores / 100)

    final = make().fit(X, y)
    coefs = final[-1].coef_[0]
    return TrainingReport(
        model=final,
        metrics={"cross_validation": model_m, "rules_baseline": rules_m,
                 "folds": folds.n_splits,
                 "feature_weights": {f: round(float(w), 3) for f, w in zip(FEATURES, coefs)}},
        n_samples=n, n_relevant=n_pos,
        beats_rules=model_m["f1"] > rules_m["f1"],
    )
