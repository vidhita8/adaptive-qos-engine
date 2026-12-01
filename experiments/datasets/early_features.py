
#!/usr/bin/env python3
"""Extract leakage-safe early-flow features from packet-event captures."""

from __future__ import annotations

import argparse
import csv
import json
import math
import statistics
from collections import defaultdict
from pathlib import Path
from typing import Any, Iterable


# Traceability and ground-truth fields. These must never enter the model
# feature matrix, except for protocol, which is an explicitly permitted input.
FLOW_METADATA_FIELDS = (
    "flow_id",
    "device_id",
    "generator_config_id",
    "label",
    "protocol",
)

PACKET_EVENT_REQUIRED_FIELDS = (
    "flow_id",
    "timestamp_ns",
    "direction",
    "packet_size",
)

# Explicit allowlist for classifier inputs. Identifiers and the target label
# are deliberately excluded. Protocol is retained as an allowed predictor.
MODEL_FEATURE_FIELDS = (
    "protocol",
    "age_s",
    "packet_count",
    "packet_size_mean",
    "packet_size_std",
    "inter_arrival_mean",
    "inter_arrival_std",
    "bytes_per_second",
    "packets_per_second",
    "direction_ratio",
)

EARLY_FEATURE_FIELDS = (
    *FLOW_METADATA_FIELDS,
    "age_s",
    "packet_count",
    "packet_size_mean",
    "packet_size_std",
    "inter_arrival_mean",
    "inter_arrival_std",
    "bytes_per_second",
    "packets_per_second",
    "direction_ratio",
)

DEFAULT_AGES_S = (1.0, 2.0, 5.0, 10.0)
DEFAULT_MIN_PACKETS = 2


def _read_csv(path: Path) -> tuple[list[str], list[dict[str, str]]]:
    """Read a CSV and return its header and rows."""
    with path.open("r", newline="", encoding="utf-8") as handle:
        reader = csv.DictReader(handle)

        if reader.fieldnames is None:
            raise ValueError(f"CSV has no header: {path}")

        return list(reader.fieldnames), list(reader)


def _validate_required_fields(
    actual_fields: Iterable[str],
    required_fields: Iterable[str],
    path: Path,
) -> None:
    """Ensure a CSV contains all required columns."""
    missing = set(required_fields) - set(actual_fields)

    if missing:
        raise ValueError(
            f"Missing required columns in {path}: {sorted(missing)}"
        )


def _parse_number(
    value: str,
    field: str,
    flow_id: str,
    *,
    minimum: float | None = None,
) -> float:
    """Parse and validate a finite numeric packet-event value."""
    try:
        number = float(value)
    except (TypeError, ValueError) as exc:
        raise ValueError(
            f"Invalid {field} for flow {flow_id}: {value!r}"
        ) from exc

    if not math.isfinite(number):
        raise ValueError(
            f"Non-finite {field} for flow {flow_id}: {value!r}"
        )

    if minimum is not None and number < minimum:
        raise ValueError(
            f"{field} must be >= {minimum} for flow {flow_id}"
        )

    return number


def _parse_integer(
    value: str,
    field: str,
    flow_id: str,
    *,
    minimum: int = 0,
) -> int:
    """Parse an integer without losing precision on large timestamps."""
    try:
        number = int(value)
    except (TypeError, ValueError) as exc:
        try:
            numeric_value = float(value)
        except (TypeError, ValueError):
            raise ValueError(
                f"Invalid integer {field} for flow {flow_id}: {value!r}"
            ) from exc

        if not math.isfinite(numeric_value):
            raise ValueError(
                f"Non-finite {field} for flow {flow_id}: {value!r}"
            ) from exc

        raise ValueError(
            f"{field} must be an integer for flow {flow_id}"
        ) from exc

    if number < minimum:
        raise ValueError(
            f"{field} must be >= {minimum} for flow {flow_id}"
        )

    return number


def _load_flow_metadata(
    flow_csv: Path,
) -> dict[str, dict[str, str]]:
    """Load one metadata record per flow."""
    fields, rows = _read_csv(flow_csv)
    _validate_required_fields(fields, FLOW_METADATA_FIELDS, flow_csv)

    metadata: dict[str, dict[str, str]] = {}

    for row in rows:
        flow_id = row["flow_id"]

        if not flow_id:
            raise ValueError(f"Empty flow_id in {flow_csv}")

        if flow_id in metadata:
            raise ValueError(
                f"Duplicate flow_id in flow CSV: {flow_id}"
            )

        for field in FLOW_METADATA_FIELDS:
            if not row.get(field):
                raise ValueError(
                    f"Missing {field} for flow {flow_id}"
                )

        metadata[flow_id] = {
            field: row[field]
            for field in FLOW_METADATA_FIELDS
        }

    return metadata


def _load_packet_events(
    packet_events_csv: Path,
    known_flow_ids: set[str],
) -> dict[str, list[tuple[int, str, int]]]:
    """Load and validate packet events grouped by flow."""
    fields, rows = _read_csv(packet_events_csv)
    _validate_required_fields(
        fields,
        PACKET_EVENT_REQUIRED_FIELDS,
        packet_events_csv,
    )

    events: dict[str, list[tuple[int, str, int]]] = defaultdict(list)

    for row in rows:
        flow_id = row["flow_id"]

        if not flow_id:
            raise ValueError(
                f"Empty flow_id in packet events: {packet_events_csv}"
            )

        if flow_id not in known_flow_ids:
            raise ValueError(
                f"Packet event references unknown flow ID: {flow_id}"
            )

        timestamp = _parse_integer(
            row["timestamp_ns"],
            "timestamp_ns",
            flow_id,
            minimum=0,
        )
        packet_size = _parse_integer(
            row["packet_size"],
            "packet_size",
            flow_id,
            minimum=1,
        )

        direction = row["direction"]

        if direction not in {"inbound", "outbound"}:
            raise ValueError(
                f"Invalid direction for flow {flow_id}: {direction!r}"
            )

        events[flow_id].append(
            (timestamp, direction, packet_size)
        )

    # Packet capture arrival order is not guaranteed to be chronological.
    # Sorting also makes equal timestamps deterministic.
    for flow_events in events.values():
        flow_events.sort(key=lambda event: event[0])

    return events


def _get_observed_events(
    events: list[tuple[int, str, int]],
    age_s: float,
) -> list[tuple[int, str, int]]:
    """Return events inside the inclusive observation window."""
    if not events:
        return []

    first_timestamp_ns = events[0][0]
    boundary_ns = first_timestamp_ns + int(
        age_s * 1_000_000_000
    )

    return [
        event
        for event in events
        if event[0] <= boundary_ns
    ]


def _calculate_features(
    observed: list[tuple[int, str, int]],
    age_s: float,
) -> dict[str, Any]:
    """Calculate features from an already-filtered observation window."""
    if len(observed) < 2:
        raise ValueError(
            "At least two observed packets are required to calculate features"
        )

    packet_sizes = [event[2] for event in observed]
    timestamps = [event[0] for event in observed]

    inter_arrivals_s = [
        (timestamps[index] - timestamps[index - 1]) / 1_000_000_000
        for index in range(1, len(timestamps))
    ]

    packet_count = len(observed)
    total_bytes = sum(packet_sizes)

    outbound_count = sum(
        1
        for _, direction, _ in observed
        if direction == "outbound"
    )

    return {
        "packet_count": packet_count,
        "packet_size_mean": statistics.fmean(packet_sizes),
        "packet_size_std": statistics.pstdev(packet_sizes),
        "inter_arrival_mean": statistics.fmean(inter_arrivals_s),
        "inter_arrival_std": statistics.pstdev(inter_arrivals_s),
        "bytes_per_second": total_bytes / age_s,
        "packets_per_second": packet_count / age_s,
        "direction_ratio": outbound_count / packet_count,
    }


def extract_early_features(
    flow_csv: str | Path,
    packet_events_csv: str | Path,
    output_csv: str | Path,
    *,
    ages_s: Iterable[float] = DEFAULT_AGES_S,
    min_packets: int = DEFAULT_MIN_PACKETS,
) -> dict[str, Any]:
    """Create one early-feature row per eligible flow and observation age.

    Only packet events at or before the observation boundary are used.
    Final flow duration, final packet counts, final byte counts, and
    flow-ending information are never used as model features.

    Flows with fewer than ``min_packets`` observed packets at an age
    are excluded from that age and counted in the returned summary.
    """
    flow_csv = Path(flow_csv)
    packet_events_csv = Path(packet_events_csv)
    output_csv = Path(output_csv)

    ages = tuple(float(age) for age in ages_s)

    if not ages:
        raise ValueError("At least one observation age is required")

    if any(not math.isfinite(age) or age <= 0 for age in ages):
        raise ValueError("Observation ages must be finite and positive")

    if len(set(ages)) != len(ages):
        raise ValueError("Observation ages must be unique")

    if (
        isinstance(min_packets, bool)
        or not isinstance(min_packets, int)
        or min_packets < 2
    ):
        raise ValueError("min_packets must be at least 2")

    metadata = _load_flow_metadata(flow_csv)

    events_by_flow = _load_packet_events(
        packet_events_csv,
        set(metadata),
    )

    output_rows: list[dict[str, Any]] = []
    excluded_by_age: dict[str, int] = {}
    eligible_by_age: dict[str, int] = {}

    for age_s in sorted(ages):
        age_key = str(age_s)
        excluded = 0
        eligible = 0

        for flow_id in sorted(metadata):
            events = events_by_flow.get(flow_id, [])

            observed = _get_observed_events(events, age_s)

            if len(observed) < min_packets:
                excluded += 1
                continue

            features = _calculate_features(observed, age_s)
            eligible += 1

            row: dict[str, Any] = {
                **metadata[flow_id],
                "age_s": age_s,
                **features,
            }

            output_rows.append(row)

        excluded_by_age[age_key] = excluded
        eligible_by_age[age_key] = eligible

    output_csv.parent.mkdir(parents=True, exist_ok=True)

    with output_csv.open("w", newline="", encoding="utf-8") as handle:
        writer = csv.DictWriter(
            handle,
            fieldnames=EARLY_FEATURE_FIELDS,
        )
        writer.writeheader()
        writer.writerows(output_rows)

    return {
        "input_flows": len(metadata),
        "input_packet_events": sum(
            len(events)
            for events in events_by_flow.values()
        ),
        "observation_ages_s": list(sorted(ages)),
        "min_packets": min_packets,
        "eligible_flows_by_age": eligible_by_age,
        "excluded_flows_by_age": excluded_by_age,
        "output_rows": len(output_rows),
        "output_csv": str(output_csv),
    }


def main() -> None:
    parser = argparse.ArgumentParser(
        description="Extract leakage-safe early-flow features."
    )

    parser.add_argument("--flows", required=True, type=Path)
    parser.add_argument("--packet-events", required=True, type=Path)
    parser.add_argument("--output", required=True, type=Path)

    parser.add_argument(
        "--ages",
        nargs="+",
        type=float,
        default=list(DEFAULT_AGES_S),
        help="Observation ages in seconds (default: 1 2 5 10).",
    )

    parser.add_argument(
        "--min-packets",
        type=int,
        default=DEFAULT_MIN_PACKETS,
        help="Minimum observed packets required per age (default: 2).",
    )

    args = parser.parse_args()

    summary = extract_early_features(
        args.flows,
        args.packet_events,
        args.output,
        ages_s=args.ages,
        min_packets=args.min_packets,
    )

    print(json.dumps(summary, indent=2))


if __name__ == "__main__":
    main()
