
"""Simple baselines for exploratory broadband traffic classification."""

from __future__ import annotations

from collections import Counter

import numpy as np
from numpy.typing import NDArray

from experiments.datasets.schema import TRAFFIC_LABELS


REQUIRED_RULE_CLASSES = (
    "interactive",
    "gaming",
    "streaming",
    "bulk",
)


class MajorityClassifier:
    """Predict the most frequent class observed during fitting."""

    def __init__(self) -> None:
        self.classes_: NDArray[np.str_] | None = None
        self.most_frequent_class_: str | None = None

    def fit(
        self,
        X: NDArray[np.float64],
        y: NDArray[np.str_],
    ) -> "MajorityClassifier":
        X = np.asarray(X)
        y = np.asarray(y, dtype=str)

        if X.ndim != 2:
            raise ValueError("X must be a two-dimensional feature matrix")

        if y.ndim != 1 or len(y) != len(X):
            raise ValueError("X and y must contain the same number of rows")

        if len(y) == 0:
            raise ValueError("Cannot fit majority classifier on empty data")

        unknown = set(y.tolist()) - set(TRAFFIC_LABELS)
        if unknown:
            raise ValueError(f"Unknown training labels: {sorted(unknown)}")

        counts = Counter(y.tolist())

        self.most_frequent_class_ = max(
            TRAFFIC_LABELS,
            key=lambda label: counts.get(label, 0),
        )
        self.classes_ = np.asarray(
            [label for label in TRAFFIC_LABELS if counts.get(label, 0)],
            dtype=str,
        )

        return self

    def predict(self, X: NDArray[np.float64]) -> NDArray[np.str_]:
        if self.most_frequent_class_ is None:
            raise RuntimeError("Classifier must be fitted before prediction")

        X = np.asarray(X)

        if X.ndim != 2:
            raise ValueError("X must be a two-dimensional feature matrix")

        return np.repeat(
            np.asarray([self.most_frequent_class_], dtype=str),
            repeats=len(X),
        )


class TrafficRuleClassifier:
    """Three-threshold, interpretable traffic classification heuristic.

    Input must contain the seven numeric features without protocol,
    in this order:

    0 packet_size_mean
    1 packet_size_std
    2 inter_arrival_mean
    3 inter_arrival_std
    4 bytes_per_second
    5 packets_per_second
    6 direction_ratio

    Thresholds are learned from class medians in the training data.
    No device identity, protocol, port, or configuration metadata is used.
    """

    def __init__(self) -> None:
        self.classes_: NDArray[np.str_] | None = None
        self.small_packet_threshold_: float | None = None
        self.gaming_packet_rate_threshold_: float | None = None
        self.streaming_byte_rate_threshold_: float | None = None

    def fit(
        self,
        X: NDArray[np.float64],
        y: NDArray[np.str_],
    ) -> "TrafficRuleClassifier":
        X = np.asarray(X, dtype=np.float64)
        y = np.asarray(y, dtype=str)

        if X.ndim != 2 or X.shape[1] != 7:
            raise ValueError(
                "TrafficRuleClassifier expects seven numeric features "
                "without protocol"
            )

        if y.ndim != 1 or len(y) != len(X):
            raise ValueError("X and y must contain the same number of rows")

        if len(y) == 0:
            raise ValueError("Cannot fit rule classifier on empty data")

        if not np.isfinite(X).all():
            raise ValueError("X contains non-finite feature values")

        unknown = set(y.tolist()) - set(TRAFFIC_LABELS)
        if unknown:
            raise ValueError(f"Unknown training labels: {sorted(unknown)}")

        observed = set(y.tolist())
        missing = set(REQUIRED_RULE_CLASSES) - observed

        if missing:
            raise ValueError(
                "TrafficRuleClassifier requires all four classes in its "
                f"training data; missing: {sorted(missing)}"
            )

        medians = {
            label: np.median(X[y == label], axis=0)
            for label in REQUIRED_RULE_CLASSES
        }

        # First split: small-packet traffic versus large-packet traffic.
        largest_small_packet_median = max(
            medians["interactive"][0],
            medians["gaming"][0],
        )
        smallest_large_packet_median = min(
            medians["streaming"][0],
            medians["bulk"][0],
        )

        self.small_packet_threshold_ = float(
            (largest_small_packet_median + smallest_large_packet_median) / 2
        )

        # Second split: gaming versus interactive using packet rate.
        self.gaming_packet_rate_threshold_ = float(
            (
                medians["interactive"][5]
                + medians["gaming"][5]
            ) / 2
        )

        # Third split: streaming versus bulk using byte rate.
        self.streaming_byte_rate_threshold_ = float(
            (
                medians["bulk"][4]
                + medians["streaming"][4]
            ) / 2
        )

        self.classes_ = np.asarray(REQUIRED_RULE_CLASSES, dtype=str)

        return self

    def predict(self, X: NDArray[np.float64]) -> NDArray[np.str_]:
        thresholds = (
            self.small_packet_threshold_,
            self.gaming_packet_rate_threshold_,
            self.streaming_byte_rate_threshold_,
        )

        if self.classes_ is None or any(
            threshold is None for threshold in thresholds
        ):
            raise RuntimeError("Classifier must be fitted before prediction")

        X = np.asarray(X, dtype=np.float64)

        if X.ndim != 2 or X.shape[1] != 7:
            raise ValueError(
                "TrafficRuleClassifier expects seven numeric features "
                "without protocol"
            )

        if not np.isfinite(X).all():
            raise ValueError("X contains non-finite feature values")

        small_packet = X[:, 0] < self.small_packet_threshold_

        predictions = np.empty(len(X), dtype="<U16")

        # Small packets: higher packet rate indicates gaming.
        small_packet_is_gaming = (
            X[:, 5] >= self.gaming_packet_rate_threshold_
        )

        predictions[small_packet & small_packet_is_gaming] = "gaming"
        predictions[small_packet & ~small_packet_is_gaming] = "interactive"

        # Large packets: higher byte rate indicates streaming.
        large_packet_is_streaming = (
            X[:, 4] >= self.streaming_byte_rate_threshold_
        )

        predictions[~small_packet & large_packet_is_streaming] = "streaming"
        predictions[~small_packet & ~large_packet_is_streaming] = "bulk"

        return predictions
