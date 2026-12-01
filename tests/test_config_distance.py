
"""Tests for dataset configuration diversity analysis and workload schemas."""

import math
import unittest

from pathlib import Path
from pydantic import ValidationError

from experiments.datasets.collect import load_plan
from experiments.datasets.config_distance import (
    FEATURE_GROUPS,
    add_category_counts,
    bitrate_to_mbps,
    config_distance_matrix,
    config_feature_vector,
    gower_distance_matrix,
    numeric_summary,
    rate_to_mbps,
)
from experiments.datasets.schema import (
    TcpMessagesSpec,
    UdpChunksSpec,
    UdpDatasetSpec,
)


class RateConversionTests(unittest.TestCase):

    def test_modem_rates_convert_to_mbps(self):
        cases = {
            "1bit": 0.000001,
            "500kbit": 0.5,
            "20mbit": 20.0,
            "50mbit": 50.0,
            "100mbit": 100.0,
            "1gbit": 1000.0,
        }

        for rate, expected in cases.items():
            with self.subTest(rate=rate):
                self.assertAlmostEqual(rate_to_mbps(rate), expected)

    def test_iperf_bitrates_convert_to_mbps(self):
        cases = {
            "3M": 3.0,
            "5M": 5.0,
            "15M": 15.0,
            "500K": 0.5,
            "1G": 1000.0,
        }

        for bitrate, expected in cases.items():
            with self.subTest(bitrate=bitrate):
                self.assertAlmostEqual(
                    bitrate_to_mbps(bitrate),
                    expected,
                )

    def test_invalid_modem_rate_is_rejected(self):
        for value in ("invalid", "", "0mbit", "-5mbit", "5T"):
            with self.subTest(value=value):
                with self.assertRaises(ValueError):
                    rate_to_mbps(value)

    def test_invalid_iperf_bitrate_is_rejected(self):
        for value in ("", "0M", "-5M", "abc", "5T", "nanM", "infM"):
            with self.subTest(value=value):
                with self.assertRaises(ValueError):
                    bitrate_to_mbps(value)


class NumericSummaryTests(unittest.TestCase):

    def test_numeric_summary(self):
        result = numeric_summary([2.0, 4.0, 6.0])

        self.assertEqual(
            result,
            {"mean": 4.0, "min": 2.0, "max": 6.0},
        )

    def test_empty_numeric_summary(self):
        self.assertEqual(
            numeric_summary([]),
            {"mean": None, "min": None, "max": None},
        )

    def test_category_counts(self):
        result = {}

        add_category_counts(
            result,
            "device",
            ["call", "game", "call"],
        )

        self.assertEqual(
            result,
            {
                "device.call.count": 2.0,
                "device.game.count": 1.0,
            },
        )


class NewWorkloadSchemaTests(unittest.TestCase):

    def tcp_message_data(self, **overrides):
        data = {
            "id": "tcp-interactive-01",
            "device_id": "call",
            "label": "interactive",
            "kind": "tcp_messages",
            "rate": 20.0,
            "duration_s": 30.0,
        }
        data.update(overrides)
        return data

    def udp_streaming_data(self, **overrides):
        data = {
            "id": "udp-streaming-01",
            "device_id": "tv1",
            "label": "streaming",
            "kind": "udp_chunks",
            "duration_s": 30.0,
            "chunk_bytes": 256_000,
            "chunk_interval_s": 2.0,
        }
        data.update(overrides)
        return data

    def udp_bulk_data(self, **overrides):
        data = {
            "id": "udp-bulk-01",
            "device_id": "bulk",
            "label": "bulk",
            "kind": "udp_chunks",
            "duration_s": 30.0,
            "rate_mbps": 5.0,
        }
        data.update(overrides)
        return data

    def test_valid_tcp_interactive_workload(self):
        stream = TcpMessagesSpec(**self.tcp_message_data())

        self.assertEqual(stream.kind, "tcp_messages")
        self.assertEqual(stream.label, "interactive")
        self.assertEqual(stream.sessions, 1)
        self.assertEqual(stream.pattern, "regular")

    def test_valid_tcp_gaming_bursty_workload(self):
        stream = TcpMessagesSpec(
            **self.tcp_message_data(
                label="gaming",
                device_id="game",
                pattern="bursty",
                burst_size=5,
                intra_burst_gap_ms=2.0,
            )
        )

        self.assertEqual(stream.label, "gaming")
        self.assertEqual(stream.pattern, "bursty")

    def test_tcp_message_payload_range_is_validated(self):
        with self.assertRaises(ValidationError):
            TcpMessagesSpec(
                **self.tcp_message_data(
                    min_payload_bytes=500,
                    max_payload_bytes=100,
                )
            )

    def test_tcp_message_burst_schedule_is_validated(self):
        with self.assertRaises(ValidationError):
            TcpMessagesSpec(
                **self.tcp_message_data(
                    rate=10.0,
                    pattern="bursty",
                    burst_size=5,
                    intra_burst_gap_ms=300.0,
                )
            )

    def test_valid_udp_streaming_workload(self):
        stream = UdpChunksSpec(**self.udp_streaming_data())

        self.assertEqual(stream.kind, "udp_chunks")
        self.assertEqual(stream.label, "streaming")
        self.assertEqual(stream.chunk_bytes, 256_000)
        self.assertEqual(stream.chunk_interval_s, 2.0)
        self.assertEqual(stream.datagram_payload_bytes, 1200)

    def test_udp_streaming_requires_chunk_size(self):
        data = self.udp_streaming_data()
        data["chunk_bytes"] = None

        with self.assertRaises(ValidationError):
            UdpChunksSpec(**data)

    def test_udp_streaming_requires_chunk_interval(self):
        data = self.udp_streaming_data()
        data["chunk_interval_s"] = None

        with self.assertRaises(ValidationError):
            UdpChunksSpec(**data)

    def test_udp_streaming_rejects_bulk_rate(self):
        with self.assertRaises(ValidationError):
            UdpChunksSpec(
                **self.udp_streaming_data(rate_mbps=5.0)
            )

    def test_valid_udp_bulk_workload(self):
        stream = UdpChunksSpec(**self.udp_bulk_data())

        self.assertEqual(stream.label, "bulk")
        self.assertEqual(stream.rate_mbps, 5.0)
        self.assertIsNone(stream.chunk_bytes)
        self.assertIsNone(stream.chunk_interval_s)

    def test_udp_bulk_requires_target_rate(self):
        data = self.udp_bulk_data()
        data["rate_mbps"] = None

        with self.assertRaises(ValidationError):
            UdpChunksSpec(**data)

    def test_udp_bulk_rejects_streaming_chunk_parameters(self):
        with self.assertRaises(ValidationError):
            UdpChunksSpec(
                **self.udp_bulk_data(chunk_bytes=100_000)
            )

    def test_udp_datagram_payload_limit_is_enforced(self):
        with self.assertRaises(ValidationError):
            UdpChunksSpec(
                **self.udp_streaming_data(
                    datagram_payload_bytes=2000
                )
            )


class ConfigFeatureVectorTests(unittest.TestCase):

    @classmethod
    def setUpClass(cls):
        plan_path = (
            Path(__file__).resolve().parents[1]
            / "experiments"
            / "datasets"
            / "configs"
            / "broadband-dataset-v1.yaml"
        )
        cls.plan = load_plan(plan_path)

    def test_all_sixteen_configs_produce_feature_vectors(self):
        self.assertEqual(len(self.plan.configs), 16)

        for config in self.plan.configs:
            with self.subTest(config=config.config_id):
                features = config_feature_vector(config)

                self.assertEqual(set(features), set(FEATURE_GROUPS))

                self.assertGreater(features["udp"]["stream_count"], 0)
                self.assertGreater(features["http"]["stream_count"], 0)
                self.assertGreater(features["tcp"]["stream_count"], 0)

                # The v1 dataset does not yet contain the new workload types.
                self.assertEqual(
                    features["tcp_messages"]["stream_count"],
                    0.0,
                )
                self.assertEqual(
                    features["udp_chunks"]["stream_count"],
                    0.0,
                )

    def test_identifiers_do_not_affect_feature_vector(self):
        config = self.plan.configs[0]

        renamed_streams = [
            stream.model_copy(update={"id": f"renamed-{index}"})
            for index, stream in enumerate(config.streams)
        ]

        renamed_config = config.model_copy(
            update={
                "config_id": "renamed-config",
                "seed": config.seed + 999,
                "description": "Different description",
                "streams": renamed_streams,
            }
        )

        self.assertEqual(
            config_feature_vector(config),
            config_feature_vector(renamed_config),
        )

    def test_empty_workload_groups_are_represented(self):
        config = self.plan.configs[0]

        udp_stream = next(
            stream
            for stream in config.streams
            if isinstance(stream, UdpDatasetSpec)
        )

        udp_only_config = config.model_copy(
            update={"streams": [udp_stream]}
        )

        features = config_feature_vector(udp_only_config)

        self.assertEqual(features["udp"]["stream_count"], 1.0)
        self.assertEqual(features["http"]["stream_count"], 0.0)
        self.assertEqual(features["tcp"]["stream_count"], 0.0)
        self.assertEqual(features["tcp_messages"]["stream_count"], 0.0)
        self.assertEqual(features["udp_chunks"]["stream_count"], 0.0)

        self.assertIsNone(features["http"]["min_chunk_bytes.mean"])
        self.assertIsNone(features["tcp"]["streams.mean"])
        self.assertIsNone(features["tcp_messages"]["rate.mean"])
        self.assertIsNone(features["udp_chunks"]["chunk_bytes.mean"])

    def test_tcp_message_workload_populates_its_feature_group(self):
        stream = TcpMessagesSpec(
            id="tcp-interactive-test",
            device_id="call",
            label="interactive",
            kind="tcp_messages",
            rate=20.0,
            duration_s=30.0,
            pattern="bursty",
            burst_size=5,
            intra_burst_gap_ms=2.0,
        )

        config = self.plan.configs[0].model_copy(
            update={"streams": [stream]}
        )

        features = config_feature_vector(config)
        group = features["tcp_messages"]

        self.assertEqual(group["stream_count"], 1.0)
        self.assertEqual(group["device.call.count"], 1.0)
        self.assertEqual(group["label.interactive.count"], 1.0)
        self.assertEqual(group["pattern.bursty.count"], 1.0)
        self.assertEqual(group["rate.mean"], 20.0)
        self.assertEqual(group["duration_s.mean"], 30.0)
        self.assertEqual(group["burst_size.mean"], 5.0)
        self.assertEqual(group["intra_burst_gap_ms.mean"], 2.0)

        self.assertEqual(features["udp"]["stream_count"], 0.0)
        self.assertEqual(features["udp_chunks"]["stream_count"], 0.0)
        self.assertEqual(features["http"]["stream_count"], 0.0)
        self.assertEqual(features["tcp"]["stream_count"], 0.0)

    def test_udp_streaming_workload_populates_its_feature_group(self):
        stream = UdpChunksSpec(
            id="udp-streaming-test",
            device_id="tv1",
            label="streaming",
            kind="udp_chunks",
            duration_s=30.0,
            chunk_bytes=256_000,
            chunk_interval_s=2.0,
            datagram_payload_bytes=1200,
        )

        config = self.plan.configs[0].model_copy(
            update={"streams": [stream]}
        )

        features = config_feature_vector(config)
        group = features["udp_chunks"]

        self.assertEqual(group["stream_count"], 1.0)
        self.assertEqual(group["device.tv1.count"], 1.0)
        self.assertEqual(group["label.streaming.count"], 1.0)
        self.assertEqual(group["duration_s.mean"], 30.0)
        self.assertEqual(group["chunk_bytes.mean"], 256_000.0)
        self.assertEqual(group["chunk_interval_s.mean"], 2.0)
        self.assertEqual(group["datagram_payload_bytes.mean"], 1200.0)
        self.assertIsNone(group["rate_mbps.mean"])

        self.assertEqual(features["udp"]["stream_count"], 0.0)
        self.assertEqual(features["tcp_messages"]["stream_count"], 0.0)
        self.assertEqual(features["http"]["stream_count"], 0.0)
        self.assertEqual(features["tcp"]["stream_count"], 0.0)

    def test_udp_bulk_workload_populates_target_rate(self):
        stream = UdpChunksSpec(
            id="udp-bulk-test",
            device_id="bulk",
            label="bulk",
            kind="udp_chunks",
            duration_s=30.0,
            rate_mbps=5.0,
        )

        config = self.plan.configs[0].model_copy(
            update={"streams": [stream]}
        )

        features = config_feature_vector(config)
        group = features["udp_chunks"]

        self.assertEqual(group["stream_count"], 1.0)
        self.assertEqual(group["device.bulk.count"], 1.0)
        self.assertEqual(group["label.bulk.count"], 1.0)
        self.assertEqual(group["rate_mbps.mean"], 5.0)
        self.assertIsNone(group["chunk_bytes.mean"])
        self.assertIsNone(group["chunk_interval_s.mean"])

    def test_numeric_features_are_finite(self):
        for config in self.plan.configs:
            features = config_feature_vector(config)

            for group, values in features.items():
                for name, value in values.items():
                    if isinstance(value, (int, float)):
                        with self.subTest(
                            config=config.config_id,
                            group=group,
                            feature=name,
                        ):
                            self.assertTrue(math.isfinite(value))


class GowerDistanceTests(unittest.TestCase):

    @classmethod
    def setUpClass(cls):
        plan_path = (
            Path(__file__).resolve().parents[1]
            / "experiments"
            / "datasets"
            / "configs"
            / "broadband-dataset-v1.yaml"
        )
        cls.plan = load_plan(plan_path)

    def test_identical_vectors_have_zero_distance(self):
        vectors = {
            "config-a": {
                "network": {"rate": 100.0},
                "composition": {"bulk.count": 2.0},
            },
            "config-b": {
                "network": {"rate": 100.0},
                "composition": {"bulk.count": 2.0},
            },
        }

        distances = gower_distance_matrix(vectors)

        self.assertEqual(distances["config-a"]["config-b"], 0.0)

    def test_numeric_features_are_normalized(self):
        vectors = {
            "config-a": {"network": {"rate": 10.0}},
            "config-b": {"network": {"rate": 20.0}},
            "config-c": {"network": {"rate": 30.0}},
        }

        distances = gower_distance_matrix(vectors)

        self.assertAlmostEqual(
            distances["config-a"]["config-b"],
            0.5,
        )
        self.assertAlmostEqual(
            distances["config-a"]["config-c"],
            1.0,
        )

    def test_distance_matrix_is_symmetric(self):
        vectors = {
            "config-a": {
                "network": {"rate": 20.0},
                "composition": {"bulk.count": 1.0},
            },
            "config-b": {
                "network": {"rate": 50.0},
                "composition": {"bulk.count": 3.0},
            },
        }

        distances = gower_distance_matrix(vectors)

        self.assertEqual(
            distances["config-a"]["config-b"],
            distances["config-b"]["config-a"],
        )

    def test_missing_category_counts_are_treated_as_zero(self):
        vectors = {
            "config-a": {
                "composition": {"bulk.count": 2.0},
            },
            "config-b": {
                "composition": {},
            },
        }

        distances = gower_distance_matrix(vectors)

        self.assertEqual(
            distances["config-a"]["config-b"],
            1.0,
        )

    def test_constant_features_contribute_zero_distance(self):
        vectors = {
            "config-a": {
                "network": {"rate": 100.0},
            },
            "config-b": {
                "network": {"rate": 100.0},
            },
        }

        distances = gower_distance_matrix(vectors)

        self.assertEqual(
            distances["config-a"]["config-b"],
            0.0,
        )

    def test_inapplicable_summaries_are_excluded(self):
        vectors = {
            "config-a": {
                "network": {"rate": 10.0},
                "tcp": {
                    "stream_count": 0.0,
                    "streams.mean": None,
                },
            },
            "config-b": {
                "network": {"rate": 20.0},
                "tcp": {
                    "stream_count": 0.0,
                    "streams.mean": None,
                },
            },
        }

        distances = gower_distance_matrix(vectors)

        self.assertAlmostEqual(
            distances["config-a"]["config-b"],
            1.0,
        )

    def test_empty_feature_vectors_are_rejected(self):
        with self.assertRaises(ValueError):
            gower_distance_matrix({})

    def test_non_finite_features_are_rejected(self):
        vectors = {
            "config-a": {"network": {"rate": 10.0}},
            "config-b": {"network": {"rate": float("nan")}},
        }

        with self.assertRaises(ValueError):
            gower_distance_matrix(vectors)

    def test_real_configurations_produce_valid_distance_matrix(self):
        distances = config_distance_matrix(self.plan.configs)
        config_count = len(self.plan.configs)

        self.assertEqual(len(distances), config_count)

        for config_id, row in distances.items():
            self.assertEqual(len(row), config_count)
            self.assertEqual(row[config_id], 0.0)

            for other_id, distance in row.items():
                with self.subTest(
                    config=config_id,
                    other=other_id,
                ):
                    self.assertGreaterEqual(distance, 0.0)
                    self.assertLessEqual(distance, 1.0)
                    self.assertAlmostEqual(
                        distance,
                        distances[other_id][config_id],
                    )

    def test_duplicate_configuration_ids_are_rejected(self):
        configs = [
            self.plan.configs[0],
            self.plan.configs[1].model_copy(
                update={"config_id": self.plan.configs[0].config_id}
            ),
        ]

        with self.assertRaises(ValueError):
            config_distance_matrix(configs)


if __name__ == "__main__":
    unittest.main()
