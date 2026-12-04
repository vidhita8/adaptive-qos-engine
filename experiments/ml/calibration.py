
"""Cross-fitted probability calibration and selective prediction evaluation."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from typing import Final

import numpy as np
from numpy.typing import NDArray
from sklearn.isotonic import IsotonicRegression
from sklearn.linear_model import LogisticRegression


DEFAULT_TARGET_PRECISION: Final[float] = 0.95
DEFAULT_ECE_BINS: Final[int] = 15
CALIBRATION_METHODS: Final[tuple[str, ...]] = (
    "raw",
    "sigmoid",
    "isotonic",
)


@dataclass(frozen=True)
class CalibrationMethodResult:
    """Cross-fitted calibration and selective-prediction results."""

    name: str
    probabilities: NDArray[np.float64]
    thresholds: dict[str, float | None]
    accepted: NDArray[np.bool_]
    ece: float
    brier_score: float
    coverage: float
    accepted_precision: float | None
    accepted_count: int


def _validate_inputs(
    true_labels: NDArray[np.str_],
    probabilities: NDArray[np.float64],
    class_labels: NDArray[np.str_],
    groups: NDArray[np.str_],
    target_precision: float,
    n_bins: int,
) -> tuple[
    NDArray[np.str_],
    NDArray[np.float64],
    NDArray[np.str_],
    NDArray[np.str_],
]:
    """Validate calibration inputs and return normalized arrays."""

    y = np.asarray(true_labels, dtype=str)
    probs = np.asarray(probabilities, dtype=np.float64)
    classes = np.asarray(class_labels, dtype=str)
    config_groups = np.asarray(groups, dtype=str)

    if y.ndim != 1 or classes.ndim != 1 or config_groups.ndim != 1:
        raise ValueError("Labels, classes, and groups must be one-dimensional.")

    if len(y) == 0:
        raise ValueError("Calibration data must not be empty.")

    if len(classes) < 2 or len(np.unique(classes)) != len(classes):
        raise ValueError("At least two unique class labels are required.")

    if len(config_groups) != len(y):
        raise ValueError("Groups and labels must have equal lengths.")

    if probs.shape != (len(y), len(classes)):
        raise ValueError(
            "Probability shape must match the number of rows and classes."
        )

    if not np.isfinite(probs).all():
        raise ValueError("Probabilities must contain only finite values.")

    if np.any(probs < 0.0) or np.any(probs > 1.0):
        raise ValueError("Probabilities must be between zero and one.")

    if not np.allclose(probs.sum(axis=1), 1.0, atol=1e-6):
        raise ValueError("Each probability row must sum to one.")

    if np.any(np.char.strip(y) == ""):
        raise ValueError("True labels must not be empty.")

    if np.any(np.char.strip(config_groups) == ""):
        raise ValueError("Configuration IDs must not be empty.")

    if not set(np.unique(y)).issubset(set(classes)):
        raise ValueError("True labels contain classes absent from class_labels.")

    if set(np.unique(y)) != set(classes):
        raise ValueError("Every class must be represented in the dataset.")

    if (
        isinstance(target_precision, bool)
        or not isinstance(target_precision, (int, float))
        or not 0.0 < target_precision <= 1.0
    ):
        raise ValueError("target_precision must be in the interval (0, 1].")

    if isinstance(n_bins, bool) or not isinstance(n_bins, int) or n_bins < 1:
        raise ValueError("n_bins must be a positive integer.")

    unique_groups = np.unique(config_groups)

    if len(unique_groups) < 2:
        raise ValueError("At least two configuration groups are required.")

    for group in unique_groups:
        training_labels = np.unique(y[config_groups != group])

        if not np.array_equal(np.sort(training_labels), np.sort(classes)):
            raise ValueError(
                f"Training configurations for {group!r} do not contain "
                "every class."
            )

    return y, probs, classes, config_groups


def _normalize_probabilities(
    probabilities: NDArray[np.float64],
) -> NDArray[np.float64]:
    """Normalize non-negative class scores into probability rows."""

    scores = np.asarray(probabilities, dtype=np.float64)

    if scores.ndim != 2 or not np.isfinite(scores).all():
        raise ValueError("Calibration scores must be a finite matrix.")

    if np.any(scores < 0.0):
        raise ValueError("Calibration scores must be non-negative.")

    row_sums = scores.sum(axis=1, keepdims=True)
    result = np.empty_like(scores)

    valid_rows = row_sums[:, 0] > 0.0
    result[valid_rows] = scores[valid_rows] / row_sums[valid_rows]
    result[~valid_rows] = 1.0 / scores.shape[1]

    return result


def _fit_sigmoid_calibrator(
    probabilities: NDArray[np.float64],
    labels: NDArray[np.str_],
    class_labels: NDArray[np.str_],
) -> list[LogisticRegression]:
    """Fit one-vs-rest Platt-style sigmoid calibrators."""

    epsilon = 1e-7
    models: list[LogisticRegression] = []

    for index, class_label in enumerate(class_labels):
        raw_scores = np.clip(
            probabilities[:, index],
            epsilon,
            1.0 - epsilon,
        )

        logits = np.log(raw_scores / (1.0 - raw_scores)).reshape(-1, 1)
        binary_labels = (labels == class_label).astype(np.int8)

        model = LogisticRegression(
            C=1.0,
            solver="lbfgs",
            max_iter=1000,
            random_state=42,
        )
        model.fit(logits, binary_labels)
        models.append(model)

    return models


def _apply_sigmoid_calibrator(
    models: list[LogisticRegression],
    probabilities: NDArray[np.float64],
) -> NDArray[np.float64]:
    """Apply fitted one-vs-rest sigmoid calibrators."""

    epsilon = 1e-7
    calibrated_columns: list[NDArray[np.float64]] = []

    for index, model in enumerate(models):
        raw_scores = np.clip(
            probabilities[:, index],
            epsilon,
            1.0 - epsilon,
        )

        logits = np.log(raw_scores / (1.0 - raw_scores)).reshape(-1, 1)
        calibrated_columns.append(model.predict_proba(logits)[:, 1])

    return _normalize_probabilities(np.column_stack(calibrated_columns))


def _fit_isotonic_calibrator(
    probabilities: NDArray[np.float64],
    labels: NDArray[np.str_],
    class_labels: NDArray[np.str_],
) -> list[IsotonicRegression]:
    """Fit one-vs-rest isotonic calibrators."""

    models: list[IsotonicRegression] = []

    for index, class_label in enumerate(class_labels):
        model = IsotonicRegression(
            y_min=0.0,
            y_max=1.0,
            out_of_bounds="clip",
        )

        model.fit(
            probabilities[:, index],
            (labels == class_label).astype(np.float64),
        )
        models.append(model)

    return models


def _apply_isotonic_calibrator(
    models: list[IsotonicRegression],
    probabilities: NDArray[np.float64],
) -> NDArray[np.float64]:
    """Apply fitted one-vs-rest isotonic calibrators."""

    calibrated_columns = [
        model.predict(probabilities[:, index])
        for index, model in enumerate(models)
    ]

    return _normalize_probabilities(np.column_stack(calibrated_columns))


def _select_precision_threshold(
    labels: NDArray[np.str_],
    probabilities: NDArray[np.float64],
    class_labels: NDArray[np.str_],
    target_precision: float,
) -> float | None:
    """Select the lowest confidence threshold meeting target precision."""

    confidence = probabilities.max(axis=1)
    predicted_indices = probabilities.argmax(axis=1)
    predicted_labels = class_labels[predicted_indices]

    candidates = np.unique(confidence)

    for threshold in np.sort(candidates):
        accepted = confidence >= threshold

        if not np.any(accepted):
            continue

        precision = float(np.mean(predicted_labels[accepted] == labels[accepted]))

        if precision >= target_precision:
            return float(threshold)

    return None


def expected_calibration_error(
    labels: NDArray[np.str_],
    probabilities: NDArray[np.float64],
    class_labels: NDArray[np.str_],
    n_bins: int = DEFAULT_ECE_BINS,
) -> float:
    """Calculate top-label expected calibration error.

    Bins are equally spaced over [0, 1]. Each bin contributes its
    sample fraction multiplied by the absolute accuracy-confidence gap.
    """

    if isinstance(n_bins, bool) or not isinstance(n_bins, int) or n_bins < 1:
        raise ValueError("n_bins must be a positive integer.")

    confidence = probabilities.max(axis=1)
    predicted_labels = class_labels[probabilities.argmax(axis=1)]
    correctness = (predicted_labels == labels).astype(np.float64)

    bin_indices = np.minimum(
        (confidence * n_bins).astype(int),
        n_bins - 1,
    )

    ece = 0.0

    for bin_index in range(n_bins):
        in_bin = bin_indices == bin_index

        if not np.any(in_bin):
            continue

        bin_accuracy = float(np.mean(correctness[in_bin]))
        bin_confidence = float(np.mean(confidence[in_bin]))
        bin_weight = float(np.mean(in_bin))

        ece += bin_weight * abs(bin_accuracy - bin_confidence)

    return float(ece)


def multiclass_brier_score(
    labels: NDArray[np.str_],
    probabilities: NDArray[np.float64],
    class_labels: NDArray[np.str_],
) -> float:
    """Calculate mean per-flow multiclass Brier score."""

    one_hot = (labels[:, None] == class_labels[None, :]).astype(np.float64)

    return float(np.mean(np.sum((probabilities - one_hot) ** 2, axis=1)))


def _build_method_result(
    name: str,
    labels: NDArray[np.str_],
    probabilities: NDArray[np.float64],
    class_labels: NDArray[np.str_],
    thresholds: dict[str, float | None],
    groups: NDArray[np.str_],
    n_bins: int,
) -> CalibrationMethodResult:
    """Build aggregate metrics for one cross-fitted method."""

    confidence = probabilities.max(axis=1)
    accepted = np.zeros(len(labels), dtype=bool)

    for group, threshold in thresholds.items():
        if threshold is None:
            continue

        group_mask = groups == group
        accepted[group_mask] = confidence[group_mask] >= threshold

    predicted_labels = class_labels[probabilities.argmax(axis=1)]
    accepted_count = int(accepted.sum())

    accepted_precision = None

    if accepted_count:
        accepted_precision = float(
            np.mean(predicted_labels[accepted] == labels[accepted])
        )

    return CalibrationMethodResult(
        name=name,
        probabilities=probabilities,
        thresholds=thresholds,
        accepted=accepted,
        ece=expected_calibration_error(
            labels,
            probabilities,
            class_labels,
            n_bins,
        ),
        brier_score=multiclass_brier_score(
            labels,
            probabilities,
            class_labels,
        ),
        coverage=float(np.mean(accepted)),
        accepted_precision=accepted_precision,
        accepted_count=accepted_count,
    )


def evaluate_cross_fitted_calibration(
    true_labels: NDArray[np.str_],
    probabilities: NDArray[np.float64],
    class_labels: NDArray[np.str_],
    groups: NDArray[np.str_],
    target_precision: float = DEFAULT_TARGET_PRECISION,
    n_bins: int = DEFAULT_ECE_BINS,
    *,
    training_probabilities: Callable[[str], NDArray[np.float64]] | None = None,
) -> dict[str, CalibrationMethodResult]:
    """Evaluate raw, sigmoid, and isotonic probabilities by held-out config.

    For each held-out configuration:
    - Fit each calibrator using OOF predictions from all other configs.
    - Calibrate the held-out configuration.
    - Select a confidence threshold using only the other configs.
    - Apply that threshold to the held-out configuration.

    For strict evaluation, supply training_probabilities. It must return
    probabilities in the original row order with the held-out rows removed,
    generated by models whose fitting and tuning both excluded that group.
    The default only cross-fits the calibration layer and is exploratory.

    Thresholds are empirical training-set thresholds. Their accepted
    precision must be evaluated on the held-out configurations.
    """

    y, raw_probs, classes, config_groups = _validate_inputs(
        true_labels,
        probabilities,
        class_labels,
        groups,
        target_precision,
        n_bins,
    )

    unique_groups = np.unique(config_groups)

    calibrated_outputs: dict[str, NDArray[np.float64]] = {
        "raw": raw_probs.copy(),
        "sigmoid": np.empty_like(raw_probs),
        "isotonic": np.empty_like(raw_probs),
    }

    thresholds: dict[str, dict[str, float | None]] = {
        method: {} for method in CALIBRATION_METHODS
    }

    for held_out_group in unique_groups:
        training_mask = config_groups != held_out_group
        validation_mask = ~training_mask

        training_labels = y[training_mask]
        validation_probs = raw_probs[validation_mask]

        if training_probabilities is None:
            raw_training_probs = raw_probs[training_mask]
        else:
            _, raw_training_probs, _, _ = _validate_inputs(
                training_labels,
                training_probabilities(str(held_out_group)),
                classes,
                config_groups[training_mask],
                target_precision,
                n_bins,
            )

        thresholds["raw"][str(held_out_group)] = _select_precision_threshold(
            training_labels,
            raw_training_probs,
            classes,
            target_precision,
        )

        sigmoid_models = _fit_sigmoid_calibrator(
            raw_training_probs,
            training_labels,
            classes,
        )

        sigmoid_training_probs = _apply_sigmoid_calibrator(
            sigmoid_models,
            raw_training_probs,
        )

        calibrated_outputs["sigmoid"][validation_mask] = (
            _apply_sigmoid_calibrator(sigmoid_models, validation_probs)
        )

        thresholds["sigmoid"][str(held_out_group)] = (
            _select_precision_threshold(
                training_labels,
                sigmoid_training_probs,
                classes,
                target_precision,
            )
        )

        isotonic_models = _fit_isotonic_calibrator(
            raw_training_probs,
            training_labels,
            classes,
        )

        isotonic_training_probs = _apply_isotonic_calibrator(
            isotonic_models,
            raw_training_probs,
        )

        calibrated_outputs["isotonic"][validation_mask] = (
            _apply_isotonic_calibrator(isotonic_models, validation_probs)
        )

        thresholds["isotonic"][str(held_out_group)] = (
            _select_precision_threshold(
                training_labels,
                isotonic_training_probs,
                classes,
                target_precision,
            )
        )

    results: dict[str, CalibrationMethodResult] = {}

    for method in CALIBRATION_METHODS:
        results[method] = _build_method_result(
            method,
            y,
            calibrated_outputs[method],
            classes,
            thresholds[method],
            config_groups,
            n_bins,
        )

    return results
