
"""Nested configuration-grouped evaluation for traffic classification."""

from __future__ import annotations

import time
from dataclasses import dataclass
from typing import Final

import numpy as np
from numpy.typing import NDArray
from sklearn.metrics import f1_score
from sklearn.model_selection import GridSearchCV, LeaveOneGroupOut

from experiments.ml.models import (
    DEFAULT_RANDOM_STATE,
    MODEL_NAMES,
    ModelName,
    build_model,
    get_parameter_grid,
)
from experiments.ml.validation import iter_loco_splits


SCORING: Final[str] = "f1_macro"


@dataclass(frozen=True)
class NestedLOCOResult:
    """Out-of-fold predictions and probabilities from nested LOCO."""

    model_name: str
    includes_protocol: bool
    flow_indices: NDArray[np.int64]
    class_labels: NDArray[np.str_]
    true_labels: NDArray[np.str_]
    predictions: NDArray[np.str_]
    probabilities: NDArray[np.float64]
    validation_configs: NDArray[np.str_]
    fold_macro_f1: dict[str, float]
    best_params: dict[str, dict[str, object]]

    @property
    def accuracy(self) -> float:
        """Pooled out-of-fold accuracy."""

        return float(np.mean(self.predictions == self.true_labels))

    @property
    def macro_f1(self) -> float:
        """Pooled out-of-fold macro-F1."""

        return float(
            f1_score(
                self.true_labels,
                self.predictions,
                average="macro",
                zero_division=0,
            )
        )


def run_nested_loco_evaluation(
    X: NDArray[np.float64],
    y: NDArray[np.str_],
    groups: NDArray[np.str_],
    model_name: ModelName,
    *,
    include_protocol: bool,
    random_state: int = DEFAULT_RANDOM_STATE,
    verbose: bool = True,
) -> NestedLOCOResult:
    """Evaluate a model using nested configuration-grouped validation.

    Outer LOCO:
        Holds out one complete generator configuration for evaluation.

    Inner LOCO:
        Selects hyperparameters using only the outer training configurations.

    The selected model is refitted on all outer training rows before
    predicting the untouched outer validation configuration.

    Both hard predictions and class probabilities are retained for every
    outer held-out flow.

    X must contain either:
        - Seven numeric features without protocol.
        - Eight features with protocol in column zero.
    """

    X = np.asarray(X, dtype=np.float64)
    y = np.asarray(y, dtype=str)
    groups = np.asarray(groups, dtype=str)

    expected_features = 8 if include_protocol else 7

    if X.ndim != 2:
        raise ValueError("X must be a two-dimensional feature matrix")

    if X.shape[1] != expected_features:
        raise ValueError(
            f"Expected {expected_features} features "
            f"{'with' if include_protocol else 'without'} protocol; "
            f"received {X.shape[1]}"
        )

    if y.ndim != 1 or groups.ndim != 1:
        raise ValueError("y and groups must be one-dimensional")

    if len(X) != len(y) or len(X) != len(groups):
        raise ValueError("X, y, and groups must contain the same number of rows")

    if not len(y):
        raise ValueError("The dataset must contain at least one row")

    if not np.isfinite(X).all():
        raise ValueError("X contains non-finite values")

    if not np.all(np.char.str_len(y) > 0):
        raise ValueError("y contains empty class labels")

    if not isinstance(random_state, int) or isinstance(random_state, bool):
        raise ValueError("random_state must be an integer")

    if not isinstance(verbose, bool):
        raise ValueError("verbose must be a boolean")

    if model_name not in MODEL_NAMES:
        raise ValueError(
            f"Unknown model {model_name!r}. "
            f"Expected one of: {MODEL_NAMES}"
        )

    class_labels = np.asarray(sorted(np.unique(y)), dtype=str)
    class_to_index = {
        label: index for index, label in enumerate(class_labels)
    }

    outer_splits = list(iter_loco_splits(X, y, groups))

    predictions = np.empty(
        len(y),
        dtype=f"<U{max(len(label) for label in class_labels)}",
    )

    probabilities = np.full(
        (len(y), len(class_labels)),
        np.nan,
        dtype=np.float64,
    )

    config_width = max(len(config_id) for config_id in groups)
    validation_configs = np.empty(
        len(y),
        dtype=f"<U{config_width}",
    )

    seen = np.zeros(len(y), dtype=bool)
    fold_macro_f1: dict[str, float] = {}
    best_params: dict[str, dict[str, object]] = {}

    parameter_grid = get_parameter_grid(model_name)
    total_start = time.perf_counter()

    for fold_number, split in enumerate(outer_splits, start=1):
        fold_start = time.perf_counter()

        train_indices = split.train_indices
        validation_indices = split.validation_indices
        validation_config = split.validation_config

        X_train = X[train_indices]
        y_train = y[train_indices]
        train_groups = groups[train_indices]

        X_validation = X[validation_indices]

        if verbose:
            print(
                f"[{model_name}] Outer fold "
                f"{fold_number}/{len(outer_splits)}: "
                f"holding out {validation_config} "
                f"({len(validation_indices)} flows)",
                flush=True,
            )

        inner_cv = LeaveOneGroupOut()

        search = GridSearchCV(
            estimator=build_model(
                model_name,
                random_state=random_state,
            ),
            param_grid=parameter_grid,
            scoring=SCORING,
            cv=inner_cv,
            refit=True,
            n_jobs=1,
            error_score="raise",
            return_train_score=False,
            verbose=0,
        )

        # Passing groups ensures inner folds also hold out complete
        # generator configurations.
        search.fit(
            X_train,
            y_train,
            groups=train_groups,
        )

        fold_predictions = search.predict(X_validation)
        fold_probabilities = search.predict_proba(X_validation)

        estimator_classes = np.asarray(search.classes_, dtype=str)

        if fold_probabilities.shape != (
            len(validation_indices),
            len(estimator_classes),
        ):
            raise RuntimeError(
                "The estimator returned an unexpected probability shape"
            )

        if not np.isfinite(fold_probabilities).all():
            raise RuntimeError(
                f"Non-finite probabilities in fold {validation_config}"
            )

        if np.any(fold_probabilities < 0.0) or np.any(
            fold_probabilities > 1.0
        ):
            raise RuntimeError(
                f"Probabilities outside [0, 1] in fold {validation_config}"
            )

        row_sums = fold_probabilities.sum(axis=1)

        if not np.allclose(row_sums, 1.0, rtol=1e-6, atol=1e-8):
            raise RuntimeError(
                f"Probability rows do not sum to one in fold "
                f"{validation_config}"
            )

        # Map estimator probability columns into the full dataset's
        # stable class order. A class absent from a training fold keeps
        # probability zero for that fold.
        try:
            estimator_column_indices = np.asarray(
                [class_to_index[label] for label in estimator_classes],
                dtype=np.int64,
            )
        except KeyError as exc:
            raise RuntimeError(
                f"Estimator returned an unknown class: {exc}"
            ) from exc

        predictions[validation_indices] = fold_predictions

        probabilities[
            np.ix_(validation_indices, estimator_column_indices)
        ] = fold_probabilities

        validation_configs[validation_indices] = validation_config
        seen[validation_indices] = True

        fold_score = float(
            f1_score(
                y[validation_indices],
                fold_predictions,
                average="macro",
                zero_division=0,
            )
        )

        fold_macro_f1[validation_config] = fold_score
        best_params[validation_config] = dict(search.best_params_)

        if verbose:
            fold_elapsed = time.perf_counter() - fold_start
            total_elapsed = time.perf_counter() - total_start

            print(
                f"[{model_name}] Completed fold "
                f"{fold_number}/{len(outer_splits)} | "
                f"macro-F1={fold_score:.4f} | "
                f"fold={fold_elapsed:.1f}s | "
                f"total={total_elapsed / 60:.1f} min",
                flush=True,
            )

    if not seen.all():
        raise RuntimeError(
            "Some rows did not receive an outer out-of-fold prediction"
        )

    if not np.isfinite(probabilities).all():
        raise RuntimeError(
            "Some rows did not receive complete out-of-fold probabilities"
        )

    if not np.allclose(
        probabilities.sum(axis=1),
        1.0,
        rtol=1e-6,
        atol=1e-8,
    ):
        raise RuntimeError(
            "Out-of-fold probability rows do not sum to one"
        )

    result = NestedLOCOResult(
        model_name=model_name,
        includes_protocol=include_protocol,
        flow_indices=np.arange(len(y), dtype=np.int64),
        class_labels=class_labels,
        true_labels=y.copy(),
        predictions=predictions,
        probabilities=probabilities,
        validation_configs=validation_configs,
        fold_macro_f1=fold_macro_f1,
        best_params=best_params,
    )

    if verbose:
        total_elapsed = time.perf_counter() - total_start

        print(
            f"[{model_name}] Nested LOCO complete | "
            f"accuracy={result.accuracy:.4f} | "
            f"macro-F1={result.macro_f1:.4f} | "
            f"elapsed={total_elapsed / 60:.1f} min",
            flush=True,
        )

    return result


def run_all_model_comparisons(
    X_with_protocol: NDArray[np.float64],
    y: NDArray[np.str_],
    groups: NDArray[np.str_],
    *,
    random_state: int = DEFAULT_RANDOM_STATE,
    verbose: bool = True,
) -> dict[str, NestedLOCOResult]:
    """Run all four model/protocol combinations.

    Returns results for:
        random_forest_with_protocol
        random_forest_without_protocol
        hist_gradient_boosting_with_protocol
        hist_gradient_boosting_without_protocol

    X_with_protocol must use the established eight-feature order,
    with protocol in column zero.
    """

    X_with_protocol = np.asarray(X_with_protocol, dtype=np.float64)

    if X_with_protocol.ndim != 2 or X_with_protocol.shape[1] != 8:
        raise ValueError(
            "X_with_protocol must contain exactly eight features"
        )

    if not isinstance(verbose, bool):
        raise ValueError("verbose must be a boolean")

    X_without_protocol = X_with_protocol[:, 1:]

    results: dict[str, NestedLOCOResult] = {}

    for model_name in MODEL_NAMES:
        for include_protocol in (True, False):
            feature_matrix = (
                X_with_protocol if include_protocol else X_without_protocol
            )

            suffix = "with_protocol" if include_protocol else "without_protocol"
            result_name = f"{model_name}_{suffix}"

            if verbose:
                print(
                    f"\nStarting experiment: {result_name}",
                    flush=True,
                )

            results[result_name] = run_nested_loco_evaluation(
                feature_matrix,
                y,
                groups,
                model_name,
                include_protocol=include_protocol,
                random_state=random_state,
                verbose=verbose,
            )

    return results
