
"""Configuration diversity analysis for generated traffic datasets."""

from __future__ import annotations

import math

from collections import Counter
from itertools import combinations
from typing import Any

from experiments.datasets.schema import (
    GeneratorConfig,
    HttpChunksSpec,
    Iperf3BulkSpec,
    TcpMessagesSpec,
    UdpChunksSpec,
    UdpDatasetSpec,
)


FEATURE_GROUPS = (
    "network",
    "composition",
    "udp",
    "tcp_messages",
    "http",
    "udp_chunks",
    "tcp",
)


def rate_to_mbps(value: str) -> float:
    """Convert a Linux traffic-control rate string to Mbps."""

    if not isinstance(value, str) or not value:
        raise ValueError("Rate must be a non-empty string")

    suffixes = {
        "bit": 0.000001,
        "kbit": 0.001,
        "mbit": 1.0,
        "gbit": 1000.0,
    }

    for suffix in sorted(suffixes, key=len, reverse=True):
        if value.endswith(suffix):
            number = value[:-len(suffix)]

            try:
                rate = float(number)
            except ValueError as exc:
                raise ValueError(f"Invalid rate: {value}") from exc

            result = rate * suffixes[suffix]

            if not math.isfinite(result) or result <= 0:
                raise ValueError(f"Invalid rate: {value}")

            return result

    raise ValueError(f"Unsupported rate format: {value}")


def bitrate_to_mbps(value: str | None) -> float | None:
    """Convert an iperf3 bitrate string to Mbps."""

    if value is None:
        return None

    if not isinstance(value, str) or not value:
        raise ValueError("Bitrate must be a non-empty string")

    suffixes = {
        "K": 0.001,
        "M": 1.0,
        "G": 1000.0,
    }

    suffix = value[-1]

    if suffix not in suffixes:
        raise ValueError(f"Unsupported bitrate format: {value}")

    try:
        number = float(value[:-1])
    except ValueError as exc:
        raise ValueError(f"Invalid bitrate: {value}") from exc

    result = number * suffixes[suffix]

    if not math.isfinite(result) or result <= 0:
        raise ValueError(f"Invalid bitrate: {value}")

    return result


def numeric_summary(values: list[float]) -> dict[str, float | None]:
    """Return mean, minimum, and maximum for numeric values."""

    if not values:
        return {
            "mean": None,
            "min": None,
            "max": None,
        }

    if any(not math.isfinite(value) for value in values):
        raise ValueError("Numeric summary values must be finite")

    return {
        "mean": sum(values) / len(values),
        "min": min(values),
        "max": max(values),
    }


def add_category_counts(
    target: dict[str, float | None],
    prefix: str,
    values: list[str],
) -> None:
    """Add one numeric count feature for every observed category."""

    counts = Counter(values)

    for category, count in sorted(counts.items()):
        target[f"{prefix}.{category}.count"] = float(count)


def _add_numeric_summaries(
    target: dict[str, float | None],
    streams: list[Any],
    fields: tuple[str, ...],
    *,
    converters: dict[str, Any] | None = None,
) -> None:
    """Add mean/min/max summaries, excluding inapplicable None values."""

    converters = converters or {}

    for field in fields:
        values: list[float] = []

        for stream in streams:
            value = getattr(stream, field)

            if value is None:
                continue

            converter = converters.get(field)

            if converter is not None:
                value = converter(value)

            if value is None:
                continue

            numeric_value = float(value)

            if not math.isfinite(numeric_value):
                raise ValueError(
                    f"Non-finite configuration value: {field}"
                )

            values.append(numeric_value)

        summary = numeric_summary(values)

        for statistic, value in summary.items():
            target[f"{field}.{statistic}"] = value


def _empty_feature_vector() -> dict[str, dict[str, float | None]]:
    """Create a stable feature structure for every configuration."""

    return {
        group: {"stream_count": 0.0}
        for group in FEATURE_GROUPS
    }


def config_feature_vector(
    config: GeneratorConfig,
) -> dict[str, dict[str, float | None]]:
    """Extract comparable features from a validated generator config.

    Identifiers, random seeds, and descriptions are deliberately excluded.
    """

    features = _empty_feature_vector()

    features["network"].update(
        {
            "modem_rate_mbps": rate_to_mbps(config.modem_rate),
            "capture_duration_s": float(config.capture_duration_s),
        }
    )

    streams = config.streams

    composition = features["composition"]
    composition["stream_count"] = float(len(streams))

    add_category_counts(
        composition,
        "kind",
        [stream.kind for stream in streams],
    )
    add_category_counts(
        composition,
        "label",
        [stream.label for stream in streams],
    )
    add_category_counts(
        composition,
        "device",
        [stream.device_id for stream in streams],
    )

    udp_streams = [
        stream
        for stream in streams
        if isinstance(stream, UdpDatasetSpec)
    ]

    udp = features["udp"]
    udp["stream_count"] = float(len(udp_streams))

    add_category_counts(
        udp,
        "device",
        [stream.device_id for stream in udp_streams],
    )
    add_category_counts(
        udp,
        "label",
        [stream.label for stream in udp_streams],
    )
    add_category_counts(
        udp,
        "pattern",
        [stream.pattern for stream in udp_streams],
    )

    _add_numeric_summaries(
        udp,
        udp_streams,
        (
            "rate",
            "duration_s",
            "sessions",
            "rounds",
            "drain_ms",
            "burst_size",
            "intra_burst_gap_ms",
            "min_payload_bytes",
            "max_payload_bytes",
            "start_delay_s",
        ),
    )

    tcp_message_streams = [
        stream
        for stream in streams
        if isinstance(stream, TcpMessagesSpec)
    ]

    tcp_messages = features["tcp_messages"]
    tcp_messages["stream_count"] = float(len(tcp_message_streams))

    add_category_counts(
        tcp_messages,
        "device",
        [stream.device_id for stream in tcp_message_streams],
    )
    add_category_counts(
        tcp_messages,
        "label",
        [stream.label for stream in tcp_message_streams],
    )
    add_category_counts(
        tcp_messages,
        "pattern",
        [stream.pattern for stream in tcp_message_streams],
    )

    _add_numeric_summaries(
        tcp_messages,
        tcp_message_streams,
        (
            "rate",
            "duration_s",
            "sessions",
            "rounds",
            "drain_ms",
            "burst_size",
            "intra_burst_gap_ms",
            "min_payload_bytes",
            "max_payload_bytes",
            "min_packets",
            "min_bytes",
            "start_delay_s",
        ),
    )

    http_streams = [
        stream
        for stream in streams
        if isinstance(stream, HttpChunksSpec)
    ]

    http = features["http"]
    http["stream_count"] = float(len(http_streams))

    add_category_counts(
        http,
        "device",
        [stream.device_id for stream in http_streams],
    )

    _add_numeric_summaries(
        http,
        http_streams,
        (
            "duration_s",
            "min_chunk_bytes",
            "max_chunk_bytes",
            "min_interval_s",
            "max_interval_s",
            "start_delay_s",
        ),
    )

    udp_chunk_streams = [
        stream
        for stream in streams
        if isinstance(stream, UdpChunksSpec)
    ]

    udp_chunks = features["udp_chunks"]
    udp_chunks["stream_count"] = float(len(udp_chunk_streams))

    add_category_counts(
        udp_chunks,
        "device",
        [stream.device_id for stream in udp_chunk_streams],
    )
    add_category_counts(
        udp_chunks,
        "label",
        [stream.label for stream in udp_chunk_streams],
    )

    _add_numeric_summaries(
        udp_chunks,
        udp_chunk_streams,
        (
            "duration_s",
            "chunk_bytes",
            "chunk_interval_s",
            "rate_mbps",
            "datagram_payload_bytes",
            "min_packets",
            "min_bytes",
            "start_delay_s",
        ),
    )

    tcp_streams = [
        stream
        for stream in streams
        if isinstance(stream, Iperf3BulkSpec)
    ]

    tcp = features["tcp"]
    tcp["stream_count"] = float(len(tcp_streams))

    add_category_counts(
        tcp,
        "device",
        [stream.device_id for stream in tcp_streams],
    )
    add_category_counts(
        tcp,
        "direction",
        [stream.direction for stream in tcp_streams],
    )

    _add_numeric_summaries(
        tcp,
        tcp_streams,
        (
            "streams",
            "rounds",
            "round_duration_s",
            "gap_s",
            "start_delay_s",
            "min_packets",
            "min_bytes",
        ),
    )

    bitrate_values = [
        bitrate_to_mbps(stream.bitrate)
        for stream in tcp_streams
        if stream.bitrate is not None
    ]

    bitrate_summary = numeric_summary(bitrate_values)

    for statistic, value in bitrate_summary.items():
        tcp[f"bitrate_mbps.{statistic}"] = value

    return features


def _validate_feature_vectors(
    vectors: dict[str, dict[str, dict[str, float | None]]],
) -> None:
    """Reject malformed or non-finite feature values."""

    if not vectors:
        raise ValueError("At least one feature vector is required")

    for config_id, groups in vectors.items():
        if not isinstance(groups, dict):
            raise ValueError(
                f"Invalid feature groups for {config_id}"
            )

        for group, values in groups.items():
            if not isinstance(values, dict):
                raise ValueError(
                    f"Invalid feature group {group} for {config_id}"
                )

            for name, value in values.items():
                if value is None:
                    continue

                if isinstance(value, bool) or not isinstance(
                    value, (int, float)
                ):
                    raise ValueError(
                        f"Non-numeric feature {group}.{name}"
                    )

                if not math.isfinite(float(value)):
                    raise ValueError(
                        f"Non-finite feature {group}.{name}"
                    )


def _prepare_feature_values(
    vectors: dict[str, dict[str, dict[str, float | None]]],
) -> tuple[
    dict[tuple[str, str], dict[str, float]],
    dict[tuple[str, str], float],
    list[str],
    int,
]:
    """Prepare varying features and their ranges for pairwise comparison.

    Globally constant features are excluded. Category-count features that
    are absent from a configuration are interpreted as zero.
    """

    config_ids = sorted(vectors)

    group_names = sorted(
        {
            group
            for groups in vectors.values()
            for group in groups
        }
    )

    feature_values: dict[tuple[str, str], dict[str, float]] = {}

    for group in group_names:
        feature_names = sorted(
            {
                feature
                for groups in vectors.values()
                for feature in groups.get(group, {})
            }
        )

        for feature in feature_names:
            is_category_count = feature.endswith(".count")
            values: dict[str, float] = {}

            for config_id in config_ids:
                group_features = vectors[config_id].get(group, {})

                if feature not in group_features:
                    if is_category_count:
                        values[config_id] = 0.0
                    continue

                value = group_features[feature]

                if value is None:
                    continue

                values[config_id] = float(value)

            if len(values) < 2:
                continue

            if max(values.values()) == min(values.values()):
                continue

            feature_values[(group, feature)] = values

    ranges = {
        key: max(values.values()) - min(values.values())
        for key, values in feature_values.items()
    }

    return feature_values, ranges, group_names, len(feature_values)


def gower_distance_report(
    vectors: dict[str, dict[str, dict[str, float | None]]],
) -> dict[str, Any]:
    """Return distances and pairwise feature-coverage diagnostics.

    Numeric features are range-normalized across the supplied configurations.
    Missing category-count features are treated as zero.
    Inapplicable numeric summaries (None) are excluded.

    Globally constant features are excluded because they carry no
    discriminatory information.

    Features are averaged within their group, then groups are averaged
    equally. Pairwise coverage counts how many globally varying features
    were actually comparable for that pair.
    """

    _validate_feature_vectors(vectors)

    config_ids = sorted(vectors)

    (
        feature_values,
        ranges,
        group_names,
        total_varying_features,
    ) = _prepare_feature_values(vectors)

    matrix = {
        config_id: {other_id: 0.0 for other_id in config_ids}
        for config_id in config_ids
    }

    comparable_counts = {
        config_id: {other_id: 0 for other_id in config_ids}
        for config_id in config_ids
    }

    coverage_matrix = {
        config_id: {other_id: 0.0 for other_id in config_ids}
        for config_id in config_ids
    }

    for config_id in config_ids:
        comparable_counts[config_id][config_id] = total_varying_features
        coverage_matrix[config_id][config_id] = (
            1.0 if total_varying_features else 0.0
        )

    for first_id, second_id in combinations(config_ids, 2):
        group_distances: list[float] = []
        comparable_count = 0

        for group in group_names:
            feature_distances: list[float] = []

            for (feature_group, feature), values in feature_values.items():
                if feature_group != group:
                    continue

                if first_id not in values or second_id not in values:
                    continue

                first_value = values[first_id]
                second_value = values[second_id]
                feature_range = ranges[(feature_group, feature)]

                distance = (
                    abs(first_value - second_value) / feature_range
                )

                feature_distances.append(distance)
                comparable_count += 1

            if feature_distances:
                group_distances.append(
                    sum(feature_distances) / len(feature_distances)
                )

        distance = (
            sum(group_distances) / len(group_distances)
            if group_distances
            else 0.0
        )

        coverage = (
            comparable_count / total_varying_features
            if total_varying_features
            else 0.0
        )

        matrix[first_id][second_id] = distance
        matrix[second_id][first_id] = distance

        comparable_counts[first_id][second_id] = comparable_count
        comparable_counts[second_id][first_id] = comparable_count

        coverage_matrix[first_id][second_id] = coverage
        coverage_matrix[second_id][first_id] = coverage

    constant_features_excluded = []

    all_feature_keys = sorted(
        {
            (group, feature)
            for groups in vectors.values()
            for group, values in groups.items()
            for feature in values
        }
    )

    for group, feature in all_feature_keys:
        is_category_count = feature.endswith(".count")
        values: list[float] = []

        for config_id in config_ids:
            group_features = vectors[config_id].get(group, {})

            if feature not in group_features:
                if is_category_count:
                    values.append(0.0)
                continue

            value = group_features[feature]

            if value is not None:
                values.append(float(value))

        if len(values) >= 2 and max(values) == min(values):
            constant_features_excluded.append(f"{group}.{feature}")

    return {
        "distances": matrix,
        "comparable_feature_counts": comparable_counts,
        "feature_coverage": coverage_matrix,
        "total_varying_features": total_varying_features,
        "constant_features_excluded": constant_features_excluded,
    }


def gower_distance_matrix(
    vectors: dict[str, dict[str, dict[str, float | None]]],
) -> dict[str, dict[str, float]]:
    """Calculate a mixed-feature Gower-style distance matrix."""

    return gower_distance_report(vectors)["distances"]


def config_distance_matrix(
    configs: list[GeneratorConfig],
) -> dict[str, dict[str, float]]:
    """Build a distance matrix directly from validated configurations."""

    if not configs:
        raise ValueError("At least one configuration is required")

    config_ids = [config.config_id for config in configs]

    if len(config_ids) != len(set(config_ids)):
        raise ValueError("Configuration IDs must be unique")

    vectors = {
        config.config_id: config_feature_vector(config)
        for config in configs
    }

    return gower_distance_matrix(vectors)


    def test_constant_features_do_not_dilute_real_distances(self):
        vectors = {
            "config-a": {
                "network": {
                    "rate": 10.0,
                    "constant": 5.0,
                },
            },
            "config-b": {
                "network": {
                    "rate": 20.0,
                    "constant": 5.0,
                },
            },
        }

        report = gower_distance_report(vectors)

        self.assertAlmostEqual(
            report["distances"]["config-a"]["config-b"],
            1.0,
        )
        self.assertEqual(
            report["constant_features_excluded"],
            ["network.constant"],
        )

    def test_pairwise_feature_coverage_reports_missing_values(self):
        vectors = {
            "config-a": {
                "network": {
                    "rate": 10.0,
                    "delay": 5.0,
                },
            },
            "config-b": {
                "network": {
                    "rate": 20.0,
                    "delay": None,
                },
            },
            "config-c": {
                "network": {
                    "rate": 30.0,
                    "delay": 15.0,
                },
            },
        }

        report = gower_distance_report(vectors)

        self.assertEqual(report["total_varying_features"], 2)

        self.assertEqual(
            report["comparable_feature_counts"]["config-a"]["config-b"],
            1,
        )
        self.assertAlmostEqual(
            report["feature_coverage"]["config-a"]["config-b"],
            0.5,
        )

        self.assertEqual(
            report["comparable_feature_counts"]["config-a"]["config-c"],
            2,
        )
        self.assertAlmostEqual(
            report["feature_coverage"]["config-a"]["config-c"],
            1.0,
        )

    def test_missing_category_counts_are_included_in_coverage(self):
        vectors = {
            "config-a": {
                "composition": {
                    "bulk.count": 2.0,
                },
            },
            "config-b": {
                "composition": {},
            },
        }

        report = gower_distance_report(vectors)

        self.assertEqual(
            report["comparable_feature_counts"]["config-a"]["config-b"],
            1,
        )
        self.assertEqual(
            report["feature_coverage"]["config-a"]["config-b"],
            1.0,
        )

    def test_all_constant_features_produce_zero_distance_and_zero_coverage(self):
        vectors = {
            "config-a": {
                "network": {"rate": 100.0},
            },
            "config-b": {
                "network": {"rate": 100.0},
            },
        }

        report = gower_distance_report(vectors)

        self.assertEqual(
            report["distances"]["config-a"]["config-b"],
            0.0,
        )
        self.assertEqual(
            report["feature_coverage"]["config-a"]["config-b"],
            0.0,
        )
        self.assertEqual(report["total_varying_features"], 0)

    def test_distance_report_matrices_are_symmetric(self):
        vectors = {
            "config-a": {
                "network": {"rate": 10.0, "delay": 5.0},
            },
            "config-b": {
                "network": {"rate": 20.0, "delay": None},
            },
        }

        report = gower_distance_report(vectors)

        for matrix_name in (
            "distances",
            "comparable_feature_counts",
            "feature_coverage",
        ):
            matrix = report[matrix_name]

            self.assertEqual(
                matrix["config-a"]["config-b"],
                matrix["config-b"]["config-a"],
            )
