
"""Leakage-checked grouped validation for exploratory traffic classification."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Iterator

import numpy as np
from numpy.typing import NDArray
from sklearn.model_selection import LeaveOneGroupOut

from experiments.ml.baselines import (
    MajorityClassifier,
    TrafficRuleClassifier,
)


@dataclass(frozen=True)
class LOCOSplit:
    """One leave-one-configuration-out train/validation split."""

    fold_index: int
    train_indices: NDArray[np.int64]
    validation_indices: NDArray[np.int64]
    train_configs: tuple[str, ...]
    validation_config: str


@dataclass(frozen=True)
class BaselinePredictions:
    """Out-of-fold predictions from both baseline classifiers."""

    flow_indices: NDArray[np.int64]
    majority_predictions: NDArray[np.str_]
    rule_predictions: NDArray[np.str_]
    true_labels: NDArray[np.str_]
    validation_configs: NDArray[np.str_]


def _validate_inputs(
    X: NDArray[np.float64],
    y: NDArray[np.str_],
    groups: NDArray[np.str_],
    run_ids: NDArray[np.str_] | None = None,
) -> tuple[
    NDArray[np.float64],
    NDArray[np.str_],
    NDArray[np.str_],
    NDArray[np.str_] | None,
]:
    X = np.asarray(X, dtype=np.float64)
    y = np.asarray(y, dtype=str)
    groups = np.asarray(groups, dtype=str)

    if X.ndim != 2:
        raise ValueError("X must be a two-dimensional feature matrix")

    if y.ndim != 1 or groups.ndim != 1:
        raise ValueError("y and groups must be one-dimensional")

    if len(X) == 0:
        raise ValueError("Cannot validate an empty dataset")

    if len(X) != len(y) or len(X) != len(groups):
        raise ValueError("X, y, and groups must contain the same number of rows")

    if not np.isfinite(X).all():
        raise ValueError("X contains non-finite values")

    if np.any(y == ""):
        raise ValueError("y contains an empty label")

    if np.any(groups == ""):
        raise ValueError("groups contains an empty configuration ID")

    if len(np.unique(groups)) < 2:
        raise ValueError("LOCO validation requires at least two configurations")

    if run_ids is not None:
        run_ids = np.asarray(run_ids, dtype=str)

        if run_ids.ndim != 1 or len(run_ids) != len(X):
            raise ValueError("run_ids must contain one ID per feature row")

        if np.any(run_ids == ""):
            raise ValueError("run_ids contains an empty run ID")

        # A run must never span multiple generator configurations.
        run_to_configs: dict[str, set[str]] = {}

        for run_id, config_id in zip(run_ids, groups):
            run_to_configs.setdefault(run_id, set()).add(config_id)

        invalid_runs = {
            run_id: sorted(configs)
            for run_id, configs in run_to_configs.items()
            if len(configs) > 1
        }

        if invalid_runs:
            first_run, configs = next(iter(invalid_runs.items()))
            raise ValueError(
                f"run ID belongs to multiple configurations: "
                f"{first_run!r} -> {configs}"
            )

    return X, y, groups, run_ids


def iter_loco_splits(
    X: NDArray[np.float64],
    y: NDArray[np.str_],
    groups: NDArray[np.str_],
    run_ids: NDArray[np.str_] | None = None,
) -> Iterator[LOCOSplit]:
    """Yield checked LOCO splits, holding out one complete config each.

    If run IDs are available, each run must belong to exactly one
    configuration and remain disjoint between training and validation.
    """

    X, y, groups, run_ids = _validate_inputs(X, y, groups, run_ids)

    splitter = LeaveOneGroupOut()

    for fold_index, (train_indices, validation_indices) in enumerate(
        splitter.split(X, y, groups),
        start=1,
    ):
        train_configs = tuple(sorted(set(groups[train_indices].tolist())))
        validation_configs = tuple(
            sorted(set(groups[validation_indices].tolist()))
        )

        if len(validation_configs) != 1:
            raise RuntimeError(
                "LOCO fold must contain exactly one validation configuration"
            )

        if set(train_configs) & set(validation_configs):
            raise RuntimeError("Configuration leakage detected in LOCO split")

        if run_ids is not None:
            train_runs = set(run_ids[train_indices].tolist())
            validation_runs = set(run_ids[validation_indices].tolist())

            if train_runs & validation_runs:
                raise RuntimeError(
                    "Run leakage detected in LOCO split: "
                    f"{sorted(train_runs & validation_runs)}"
                )

        yield LOCOSplit(
            fold_index=fold_index,
            train_indices=train_indices.astype(np.int64, copy=False),
            validation_indices=validation_indices.astype(np.int64, copy=False),
            train_configs=train_configs,
            validation_config=validation_configs[0],
        )


def run_loco_baselines(
    X: NDArray[np.float64],
    y: NDArray[np.str_],
    groups: NDArray[np.str_],
    run_ids: NDArray[np.str_] | None = None,
) -> BaselinePredictions:
    """Generate out-of-fold predictions for both baseline classifiers.

    X must contain the seven numeric features without protocol.
    Both baselines receive the same protocol-free input.
    """

    X, y, groups, run_ids = _validate_inputs(X, y, groups, run_ids)

    if X.shape[1] != 7:
        raise ValueError(
            "Baseline validation expects seven numeric features "
            "without protocol"
        )

    majority_predictions = np.empty(len(y), dtype="<U16")
    rule_predictions = np.empty(len(y), dtype="<U16")

    config_width = max(len(config_id) for config_id in groups)
    validation_configs = np.empty(
        len(y),
        dtype=f"<U{config_width}",
    )

    seen = np.zeros(len(y), dtype=bool)

    for split in iter_loco_splits(X, y, groups, run_ids):
        train_X = X[split.train_indices]
        train_y = y[split.train_indices]
        validation_X = X[split.validation_indices]

        majority = MajorityClassifier().fit(train_X, train_y)
        rule = TrafficRuleClassifier().fit(train_X, train_y)

        majority_predictions[split.validation_indices] = majority.predict(
            validation_X
        )
        rule_predictions[split.validation_indices] = rule.predict(
            validation_X
        )

        validation_configs[split.validation_indices] = split.validation_config
        seen[split.validation_indices] = True

    if not seen.all():
        raise RuntimeError("Some rows did not receive an out-of-fold prediction")

    return BaselinePredictions(
        flow_indices=np.arange(len(y), dtype=np.int64),
        majority_predictions=majority_predictions,
        rule_predictions=rule_predictions,
        true_labels=y.copy(),
        validation_configs=validation_configs,
    )
