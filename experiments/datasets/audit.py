
"""Read-only integrity and ML suitability audit for broadband datasets."""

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
OPTIONAL_METADATA_FIELDS = ("run_id",)

# This is the explicit full-flow model feature policy.
# Early-flow models use the corresponding features reconstructed from
# packet events, not these full-flow summaries.
ML_ALLOWED_FEATURES = (
    "protocol",
    "packet_size_mean",
    "packet_size_std",
    "inter_arrival_mean",
    "inter_arrival_std",
    "bytes_per_second",
    "packets_per_second",
    "direction_ratio",
)

ML_EXCLUDED_FEATURES = (
    "flow_id",
    "device_id",
    "generator_config_id",
    "duration_s",
    "run_id",
)

ML_TARGET_FIELDS = ("label",)


def _build_allowed_protocols(
    plan: DatasetPlan,
) -> dict[tuple[str, str, str], set[str]]:
    """Map each configured config/device/label combination to transports."""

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


def _empty_class_counts() -> dict[str, int]:
    return {label: 0 for label in TRAFFIC_LABELS}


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
            "counts": _empty_class_counts(),
            "percentages": {
                label: 0.0 for label in TRAFFIC_LABELS
            },
        },
        "config_counts": {},
        "device_counts": {},
        "per_config_class_balance": {},
        "per_device_class_balance": {},
        "protocol_class_counts": {
            protocol: _empty_class_counts()
            for protocol in sorted(VALID_PROTOCOLS)
        },
        "device_class_counts": {
            device: _empty_class_counts()
            for device in sorted(DEVICE_IDS)
        },
        "protocol_device_class_counts": {},
        "run_identity": {
            "available": False,
            "unique_runs": None,
            "config_to_run_cardinality": None,
            "run_to_config_cardinality": None,
            "rows_missing_run_id": None,
        },
        "ml_feature_policy": {
            "allowed": list(ML_ALLOWED_FEATURES),
            "excluded": list(ML_EXCLUDED_FEATURES),
            "target": list(ML_TARGET_FIELDS),
        },
        "ml_assessment": {
            "suitable_for_integrity": False,
            "limitations": [],
        },
    }


def _percentages(counts: Counter[str], total: int) -> dict[str, float]:
    return {
        label: round(100 * counts.get(label, 0) / total, 2)
        if total
        else 0.0
        for label in TRAFFIC_LABELS
    }


def _run_identity_report(
    config_runs: dict[str, set[str]],
    run_configs: dict[str, set[str]],
    rows_missing_run_id: int,
    run_id_column_present: bool,
) -> dict[str, Any]:
    """Report run/config cardinality without assuming independence."""

    available = (
        run_id_column_present
        and rows_missing_run_id == 0
        and bool(run_configs)
    )

    if not available:
        return {
            "available": False,
            "unique_runs": None,
            "config_to_run_cardinality": None,
            "run_to_config_cardinality": None,
            "rows_missing_run_id": (
                rows_missing_run_id if run_id_column_present else None
            ),
        }

    return {
        "available": True,
        "unique_runs": len(run_configs),
        "config_to_run_cardinality": {
            config_id: len(run_ids)
            for config_id, run_ids in sorted(config_runs.items())
        },
        "run_to_config_cardinality": {
            run_id: len(config_ids)
            for run_id, config_ids in sorted(run_configs.items())
        },
        "rows_missing_run_id": 0,
    }


def audit_csv_integrity(
    csv_path: Path,
    plan: DatasetPlan,
) -> dict[str, Any]:
    """Validate CSV integrity and summarize ML-relevant dataset properties.

    The required flow schema remains unchanged. A trailing optional run_id
    column is accepted for datasets that explicitly provide run identity.
    """

    errors: list[str] = []
    flow_ids: set[str] = set()

    class_counts: Counter[str] = Counter()
    config_counts: Counter[str] = Counter()
    device_counts: Counter[str] = Counter()

    config_class_counts: dict[str, Counter[str]] = defaultdict(Counter)
    device_class_counts: dict[str, Counter[str]] = defaultdict(Counter)

    protocol_class_counts: dict[str, Counter[str]] = {
        protocol: Counter()
        for protocol in VALID_PROTOCOLS
    }

    protocol_device_class_counts: dict[
        str, dict[str, Counter[str]]
    ] = defaultdict(lambda: defaultdict(Counter))

    config_runs: dict[str, set[str]] = defaultdict(set)
    run_configs: dict[str, set[str]] = defaultdict(set)

    known_configs = {cfg.config_id for cfg in plan.configs}
    allowed_protocols = _build_allowed_protocols(plan)

    total_rows = 0
    valid_rows = 0
    rows_missing_run_id = 0
    numeric_invalid_counts: Counter[str] = Counter()

    run_id_column_present = False

    try:
        with csv_path.open("r", newline="", encoding="utf-8") as handle:
            reader = csv.DictReader(
                handle,
                restkey=EXTRA_FIELDS_KEY,
                restval=None,
                strict=True,
            )

            fieldnames = reader.fieldnames

            if fieldnames == EXPECTED_COLUMNS:
                run_id_column_present = False
            elif fieldnames == EXPECTED_COLUMNS + ["run_id"]:
                run_id_column_present = True
            else:
                return _empty_report(
                    "Unexpected CSV columns. "
                    f"Expected {EXPECTED_COLUMNS} "
                    f"or {EXPECTED_COLUMNS + ['run_id']}, "
                    f"received {fieldnames}"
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
                            f"Row {row_number}: duplicate flow_id "
                            f"{flow_id!r}"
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
                            invalid_reason = (
                                "direction_ratio outside [0, 1]"
                            )

                        if invalid_reason is not None:
                            errors.append(
                                f"Row {row_number}: {invalid_reason} "
                                f"for {field}: {value}"
                            )
                            numeric_invalid_counts[field] += 1
                            row_valid = False

                    run_id = None

                    if run_id_column_present:
                        raw_run_id = row.get("run_id")
                        run_id = (
                            raw_run_id.strip()
                            if raw_run_id is not None
                            else ""
                        )

                        if not run_id:
                            rows_missing_run_id += 1

                    if not row_valid:
                        continue

                    valid_rows += 1
                    class_counts[label] += 1
                    config_counts[config_id] += 1
                    device_counts[device_id] += 1

                    config_class_counts[config_id][label] += 1
                    device_class_counts[device_id][label] += 1

                    protocol_class_counts[protocol][label] += 1
                    protocol_device_class_counts[protocol][device_id][
                        label
                    ] += 1

                    if run_id:
                        config_runs[config_id].add(run_id)
                        run_configs[run_id].add(config_id)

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
            "percentages": _percentages(counts, total),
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
            "percentages": _percentages(counts, total),
        }

    class_balance = {
        "total": valid_rows,
        "counts": {
            label: class_counts.get(label, 0)
            for label in TRAFFIC_LABELS
        },
        "percentages": _percentages(class_counts, valid_rows),
    }

    protocol_counts_report = {
        protocol: {
            label: protocol_class_counts[protocol].get(label, 0)
            for label in TRAFFIC_LABELS
        }
        for protocol in sorted(VALID_PROTOCOLS)
    }

    device_class_counts_report = {
        device_id: {
            label: device_class_counts[device_id].get(label, 0)
            for label in TRAFFIC_LABELS
        }
        for device_id in sorted(DEVICE_IDS)
    }

    joint_counts_report = {
        protocol: {
            device_id: {
                label: protocol_device_class_counts[protocol][
                    device_id
                ].get(label, 0)
                for label in TRAFFIC_LABELS
            }
            for device_id in sorted(DEVICE_IDS)
        }
        for protocol in sorted(VALID_PROTOCOLS)
    }

    run_identity = _run_identity_report(
        config_runs=config_runs,
        run_configs=run_configs,
        rows_missing_run_id=rows_missing_run_id,
        run_id_column_present=run_id_column_present,
    )

    limitations: list[str] = []

    if not run_id_column_present:
        limitations.append("run_id is absent")
    elif rows_missing_run_id:
        limitations.append(
            f"run_id is missing from {rows_missing_run_id} rows"
        )

    limitations.append(
        "packet-level event data is not present in this flow summary CSV"
    )
    limitations.append(
        "early-flow features cannot be reconstructed from this CSV alone"
    )
    limitations.append(
        "device_id is excluded from model features because it can encode "
        "the traffic label"
    )
    limitations.append(
        "protocol is allowed as a runtime feature but its class "
        "distribution must be evaluated for shortcut learning"
    )

    ml_assessment = {
        "suitable_for_integrity": not errors,
        "limitations": limitations,
        "run_identity_available": run_identity["available"],
        "packet_events_available": False,
        "early_flow_reconstruction_available": False,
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
        "protocol_class_counts": protocol_counts_report,
        "device_class_counts": device_class_counts_report,
        "protocol_device_class_counts": joint_counts_report,
        "run_identity": run_identity,
        "ml_feature_policy": {
            "allowed": list(ML_ALLOWED_FEATURES),
            "excluded": list(ML_EXCLUDED_FEATURES),
            "target": list(ML_TARGET_FIELDS),
        },
        "ml_assessment": ml_assessment,
    }


def main() -> int:
    """Run the dataset integrity audit and write its JSON report."""

    import argparse
    import json
    import sys

    from experiments.datasets.schema import DatasetPlan

    parser = argparse.ArgumentParser(
        description="Audit a generated broadband traffic dataset."
    )
    parser.add_argument(
        "--csv",
        type=Path,
        default=DEFAULT_CSV,
        help="Path to the generated flows CSV.",
    )
    parser.add_argument(
        "--plan",
        type=Path,
        default=(
            ROOT
            / "experiments"
            / "datasets"
            / "configs"
            / "broadband-dataset-v1.yaml"
        ),
        help="Path to the dataset YAML plan.",
    )
    parser.add_argument(
        "--output",
        type=Path,
        default=DEFAULT_OUTPUT,
        help="Path where the JSON audit report will be written.",
    )

    args = parser.parse_args()

    try:
        import yaml

        plan_data = yaml.safe_load(args.plan.read_text(encoding="utf-8"))
        plan = DatasetPlan.model_validate(plan_data)

        report = audit_csv_integrity(args.csv, plan)

        args.output.parent.mkdir(parents=True, exist_ok=True)
        args.output.write_text(
            json.dumps(report, indent=2, sort_keys=True) + "\n",
            encoding="utf-8",
        )

    except (OSError, ValueError, TypeError) as exc:
        print(f"Audit failed: {exc}", file=sys.stderr)
        return 2

    print(f"Dataset: {args.csv}")
    print(f"Plan:    {args.plan}")
    print(f"Report:  {args.output}")
    print(f"Rows:    {report['valid_rows']}/{report['total_rows']}")
    print(f"Valid:   {report['valid']}")

    if report["ml_assessment"]["limitations"]:
        print("\nML limitations:")
        for limitation in report["ml_assessment"]["limitations"]:
            print(f"- {limitation}")

    if report["errors"]:
        print(f"\nIntegrity errors: {len(report['errors'])}")
        for error in report["errors"][:20]:
            print(f"- {error}")

    return 0 if report["valid"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
