
"""Leakage-conscious loader for exploratory v1 flow classification."""

from __future__ import annotations

import csv
import math
from dataclasses import dataclass
from pathlib import Path
from typing import Final

import numpy as np
from numpy.typing import NDArray

from experiments.datasets.audit import DEFAULT_CSV, ML_ALLOWED_FEATURES
from experiments.datasets.schema import TRAFFIC_LABELS


NUMERIC_FEATURES: Final[tuple[str, ...]] = tuple(
    feature for feature in ML_ALLOWED_FEATURES if feature != "protocol"
)

FEATURE_NAMES: Final[tuple[str, ...]] = (
    "protocol",
    *NUMERIC_FEATURES,
)

REQUIRED_COLUMNS: Final[tuple[str, ...]] = (
    "flow_id",
    "device_id",
    "generator_config_id",
    "label",
    *FEATURE_NAMES,
)

OPTIONAL_COLUMNS: Final[tuple[str, ...]] = ("run_id",)

PROTOCOL_ENCODING: Final[dict[str, float]] = {
    "tcp": 0.0,
    "udp": 1.0,
}

LABEL_TO_INDEX: Final[dict[str, int]] = {
    label: index for index, label in enumerate(TRAFFIC_LABELS)
}


@dataclass(frozen=True)
class ExploratoryDataset:
    """Validated model inputs and separate flow metadata."""

    X: NDArray[np.float64]
    y: NDArray[np.str_]
    groups: NDArray[np.str_]
    feature_names: tuple[str, ...]
    flow_ids: tuple[str, ...]
    device_ids: tuple[str, ...]
    config_ids: tuple[str, ...]

    @property
    def row_count(self) -> int:
        return int(self.X.shape[0])

    @property
    def feature_count(self) -> int:
        return int(self.X.shape[1])

    @property
    def config_count(self) -> int:
        return len(set(self.groups.tolist()))

    @property
    def class_counts(self) -> dict[str, int]:
        return {
            label: int(np.count_nonzero(self.y == label))
            for label in TRAFFIC_LABELS
        }

    def without_protocol(self) -> NDArray[np.float64]:
        """Return a copy of the numeric-only feature matrix."""

        return self.X[:, 1:].copy()


def _validate_header(fieldnames: list[str] | None) -> None:
    if fieldnames is None:
        raise ValueError("Dataset CSV is empty or has no header")

    expected = list(REQUIRED_COLUMNS)
    optional = expected + ["duration_s", "bytes_per_second"]

    # The full Step 5 flow schema is checked by the integrity audit.
    # Here we require only the fields consumed by this loader, while
    # allowing the known optional run_id metadata column.
    missing = sorted(set(REQUIRED_COLUMNS) - set(fieldnames))

    if missing:
        raise ValueError(f"Dataset CSV is missing required columns: {missing}")

    if len(fieldnames) != len(set(fieldnames)):
        raise ValueError("Dataset CSV contains duplicate column names")

    unknown_required = set(expected) - set(fieldnames)

    if unknown_required:
        raise ValueError(
            f"Dataset CSV is missing required columns: "
            f"{sorted(unknown_required)}"
        )

    if "run_id" in fieldnames and fieldnames[-1] != "run_id":
        raise ValueError("Optional run_id column must be the final column")


def load_exploratory_data(
    csv_path: Path = DEFAULT_CSV,
) -> ExploratoryDataset:
    """Load all valid v1 rows for grouped exploratory evaluation.

    This function does not create a train/test split. Configuration IDs
    are returned separately for use as LOCO groups and never enter X.
    """

    csv_path = Path(csv_path)

    features: list[list[float]] = []
    labels: list[str] = []
    groups: list[str] = []

    flow_ids: list[str] = []
    device_ids: list[str] = []
    config_ids: list[str] = []

    seen_flow_ids: set[str] = set()

    try:
        handle = csv_path.open("r", newline="", encoding="utf-8")
    except OSError as exc:
        raise ValueError(f"Unable to open dataset CSV {csv_path}: {exc}") from exc

    with handle:
        reader = csv.DictReader(handle, strict=True)
        _validate_header(reader.fieldnames)

        try:
            for row_number, row in enumerate(reader, start=2):
                flow_id = (row.get("flow_id") or "").strip()
                device_id = (row.get("device_id") or "").strip()
                config_id = (
                    row.get("generator_config_id") or ""
                ).strip()
                label = (row.get("label") or "").strip()
                protocol = (row.get("protocol") or "").strip().lower()

                if not flow_id or not device_id or not config_id or not label:
                    raise ValueError(
                        f"Row {row_number}: missing flow or grouping metadata"
                    )

                if flow_id in seen_flow_ids:
                    raise ValueError(
                        f"Row {row_number}: duplicate flow_id {flow_id!r}"
                    )

                seen_flow_ids.add(flow_id)

                if label not in LABEL_TO_INDEX:
                    raise ValueError(
                        f"Row {row_number}: unknown label {label!r}"
                    )

                if protocol not in PROTOCOL_ENCODING:
                    raise ValueError(
                        f"Row {row_number}: unsupported protocol {protocol!r}"
                    )

                row_features = [PROTOCOL_ENCODING[protocol]]

                for feature in NUMERIC_FEATURES:
                    raw_value = row.get(feature)

                    try:
                        value = float(raw_value)
                    except (TypeError, ValueError) as exc:
                        raise ValueError(
                            f"Row {row_number}: invalid {feature}: "
                            f"{raw_value!r}"
                        ) from exc

                    if not math.isfinite(value):
                        raise ValueError(
                            f"Row {row_number}: non-finite {feature}"
                        )

                    row_features.append(value)

                features.append(row_features)
                labels.append(label)
                groups.append(config_id)

                flow_ids.append(flow_id)
                device_ids.append(device_id)
                config_ids.append(config_id)

        except csv.Error as exc:
            raise ValueError(
                f"Malformed CSV data near line {reader.line_num}: {exc}"
            ) from exc

    if not features:
        raise ValueError("Dataset contains no flow rows")

    X = np.asarray(features, dtype=np.float64)
    y = np.asarray(labels, dtype=str)
    group_array = np.asarray(groups, dtype=str)

    if X.ndim != 2 or X.shape[1] != len(FEATURE_NAMES):
        raise ValueError("Unexpected model feature matrix shape")

    if not np.isfinite(X).all():
        raise ValueError("Model feature matrix contains non-finite values")

    if not np.all(np.isin(y, TRAFFIC_LABELS)):
        raise ValueError("Model target contains an unknown traffic label")

    return ExploratoryDataset(
        X=X,
        y=y,
        groups=group_array,
        feature_names=FEATURE_NAMES,
        flow_ids=tuple(flow_ids),
        device_ids=tuple(device_ids),
        config_ids=tuple(config_ids),
    )
