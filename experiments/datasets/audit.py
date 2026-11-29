
"""Read-only integrity audit for the generated broadband traffic dataset."""

from __future__ import annotations

import csv
import math
from collections import Counter, defaultdict
from pathlib import Path
from typing import Any

from experiments.datasets.collect import EXPECTED_COLUMNS, stream_protocol
from experiments.datasets.schema import DEVICE_IDS, TRAFFIC_LABELS, DatasetPlan


ROOT = Path(__file__).resolve().parents[2]

DEFAULT_CSV = (
    ROOT
    / "experiments"
    / "datasets"
    / "generated"
    / "broadband-dataset-v1"
    / "flows.csv"
)

DEFAULT_OUTPUT = (
    ROOT
    / "experiments"
    / "datasets"
    / "generated"
    / "broadband-dataset-v1"
    / "audit_report.json"
)

NUMERIC_FEATURES = (
    "packet_size_mean",
    "packet_size_std",
    "inter_arrival_mean",
    "inter_arrival_std",
    "duration_s",
    "bytes_per_second",
    "packets_per_second",
    "direction_ratio",
)

VALID_PROTOCOLS = {"tcp", "udp"}
EXTRA_FIELDS_KEY = "_extra_fields"


def _build_allowed_protocols(
    plan: DatasetPlan,
) -> dict[tuple[str, str, str], set[str]]:
    """Map each configured config/device/label combination to its transports."""

    allowed: dict[tuple[str, str, str], set[str]] = defaultdict(set)

    for config in plan.configs:
        for stream in config.streams:
            key = (
                config.config_id,
                stream.device_id,
                stream.label,
            )
            allowed[key].add(stream_protocol(stream))

    return allowed


def _empty_report(error: str) -> dict[str, Any]:
    """Return a consistent report when the CSV header cannot be used."""

    return {
        "valid": False,
        "total_rows": 0,
        "valid_rows": 0,
        "errors": [error],
        "numeric_invalid_counts": {},
        "class_balance": {
            "total": 0,
            "counts": {label: 0 for label in TRAFFIC_LABELS},
            "percentages": {label: 0.0 for label in TRAFFIC_LABELS},
        },
        "config_counts": {},
        "device_counts": {},
        "per_config_class_balance": {},
        "per_device_class_balance": {},
    }


def audit_csv_integrity(
    csv_path: Path,
    plan: DatasetPlan,
) -> dict[str, Any]:
    """Validate CSV structure, identifiers, protocols, and feature values."""

    errors: list[str] = []
    flow_ids: set[str] = set()

    class_counts: Counter[str] = Counter()
    config_counts: Counter[str] = Counter()
    device_counts: Counter[str] = Counter()

    config_class_counts: dict[str, Counter[str]] = defaultdict(Counter)
    device_class_counts: dict[str, Counter[str]] = defaultdict(Counter)

    known_configs = {cfg.config_id for cfg in plan.configs}
    allowed_protocols = _build_allowed_protocols(plan)

    total_rows = 0
    valid_rows = 0
    numeric_invalid_counts: Counter[str] = Counter()

    try:
        with csv_path.open("r", newline="", encoding="utf-8") as handle:
            reader = csv.DictReader(
                handle,
                restkey=EXTRA_FIELDS_KEY,
                restval=None,
                strict=True,
            )

            if reader.fieldnames != EXPECTED_COLUMNS:
                return _empty_report(
                    "Unexpected CSV columns. "
                    f"Expected {EXPECTED_COLUMNS}, "
                    f"received {reader.fieldnames}"
                )

            try:
                for row_number, row in enumerate(reader, start=2):
                    total_rows += 1
                    row_valid = True

                    if row.get(EXTRA_FIELDS_KEY) is not None:
                        errors.append(
                            f"Row {row_number}: unexpected extra fields "
                            f"{row[EXTRA_FIELDS_KEY]!r}"
                        )
                        continue

                    missing = [
                        field
                        for field in EXPECTED_COLUMNS
                        if row.get(field) is None
                        or not row[field].strip()
                    ]

                    if missing:
                        errors.append(
                            f"Row {row_number}: missing fields {missing}"
                        )
                        continue

                    flow_id = row["flow_id"]

                    if flow_id in flow_ids:
                        errors.append(
                            f"Row {row_number}: duplicate flow_id {flow_id!r}"
                        )
                        row_valid = False
                    else:
                        flow_ids.add(flow_id)

                    device_id = row["device_id"]
                    config_id = row["generator_config_id"]
                    label = row["label"]
                    protocol = row["protocol"]

                    if device_id not in DEVICE_IDS:
                        errors.append(
                            f"Row {row_number}: unknown device_id "
                            f"{device_id!r}"
                        )
                        row_valid = False

                    if config_id not in known_configs:
                        errors.append(
                            f"Row {row_number}: unknown generator_config_id "
                            f"{config_id!r}"
                        )
                        row_valid = False

                    if label not in TRAFFIC_LABELS:
                        errors.append(
                            f"Row {row_number}: invalid label {label!r}"
                        )
                        row_valid = False

                    combination = (config_id, device_id, label)

                    if combination not in allowed_protocols:
                        errors.append(
                            f"Row {row_number}: device/label combination "
                            f"is not defined in config {config_id!r}: "
                            f"device={device_id!r}, label={label!r}"
                        )
                        row_valid = False

                    if protocol not in VALID_PROTOCOLS:
                        errors.append(
                            f"Row {row_number}: invalid protocol "
                            f"{protocol!r}"
                        )
                        row_valid = False
                    elif (
                        combination in allowed_protocols
                        and protocol not in allowed_protocols[combination]
                    ):
                        expected = sorted(allowed_protocols[combination])
                        errors.append(
                            f"Row {row_number}: protocol {protocol!r} "
                            f"is not configured for "
                            f"config={config_id!r}, device={device_id!r}, "
                            f"label={label!r}; expected one of {expected}"
                        )
                        row_valid = False

                    for field in NUMERIC_FEATURES:
                        try:
                            value = float(row[field])
                        except (TypeError, ValueError):
                            errors.append(
                                f"Row {row_number}: non-numeric value "
                                f"for {field}: {row[field]!r}"
                            )
                            numeric_invalid_counts[field] += 1
                            row_valid = False
                            continue

                        if not math.isfinite(value):
                            errors.append(
                                f"Row {row_number}: non-finite value "
                                f"for {field}: {row[field]!r}"
                            )
                            numeric_invalid_counts[field] += 1
                            row_valid = False
                            continue

                        invalid_reason = None

                        if value < 0:
                            invalid_reason = "negative value"
                        elif field == "direction_ratio" and value > 1:
                            invalid_reason = "direction_ratio outside [0, 1]"

                        if invalid_reason is not None:
                            errors.append(
                                f"Row {row_number}: {invalid_reason} "
                                f"for {field}: {value}"
                            )
                            numeric_invalid_counts[field] += 1
                            row_valid = False

                    if not row_valid:
                        continue

                    valid_rows += 1
                    class_counts[label] += 1
                    config_counts[config_id] += 1
                    device_counts[device_id] += 1

                    config_class_counts[config_id][label] += 1
                    device_class_counts[device_id][label] += 1

            except csv.Error as exc:
                errors.append(
                    f"Malformed CSV data near line {reader.line_num}: {exc}"
                )

    except (OSError, UnicodeError, csv.Error) as exc:
        errors.append(f"Unable to read CSV file {csv_path}: {exc}")

    expected_classes = set(TRAFFIC_LABELS)
    per_config: dict[str, Any] = {}

    for config_id in sorted(known_configs):
        counts = config_class_counts[config_id]
        total = sum(counts.values())

        per_config[config_id] = {
            "total": total,
            "counts": {
                label: counts.get(label, 0)
                for label in TRAFFIC_LABELS
            },
            "percentages": {
                label: round(100 * counts.get(label, 0) / total, 2)
                if total
                else 0.0
                for label in TRAFFIC_LABELS
            },
            "missing_classes": sorted(expected_classes - set(counts)),
        }

    per_device: dict[str, Any] = {}

    for device_id in sorted(DEVICE_IDS):
        counts = device_class_counts[device_id]
        total = sum(counts.values())

        per_device[device_id] = {
            "total": total,
            "counts": {
                label: counts.get(label, 0)
                for label in TRAFFIC_LABELS
            },
            "percentages": {
                label: round(100 * counts.get(label, 0) / total, 2)
                if total
                else 0.0
                for label in TRAFFIC_LABELS
            },
        }

    class_balance = {
        "total": valid_rows,
        "counts": {
            label: class_counts.get(label, 0)
            for label in TRAFFIC_LABELS
        },
        "percentages": {
            label: round(100 * class_counts.get(label, 0) / valid_rows, 2)
            if valid_rows
            else 0.0
            for label in TRAFFIC_LABELS
        },
    }

    return {
        "valid": not errors,
        "total_rows": total_rows,
        "valid_rows": valid_rows,
        "errors": errors,
        "numeric_invalid_counts": dict(
            sorted(numeric_invalid_counts.items())
        ),
        "class_balance": class_balance,
        "config_counts": dict(sorted(config_counts.items())),
        "device_counts": dict(sorted(device_counts.items())),
        "per_config_class_balance": per_config,
        "per_device_class_balance": per_device,
    }
