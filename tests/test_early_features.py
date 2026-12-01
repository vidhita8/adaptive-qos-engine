
import csv
import tempfile
import unittest
from pathlib import Path

from experiments.datasets.early_features import (
    EARLY_FEATURE_FIELDS,
    MODEL_FEATURE_FIELDS,
    extract_early_features,
)
from experiments.datasets.config_distance import (
    gower_distance_report,
)


class EarlyFeatureTests(unittest.TestCase):

    def setUp(self):
        self.temp_dir = tempfile.TemporaryDirectory()
        self.root = Path(self.temp_dir.name)

        self.flows_csv = self.root / "flows.csv"
        self.events_csv = self.root / "packet_events.csv"
        self.output_csv = self.root / "early_features.csv"

        self.write_flows([
            {
                "flow_id": "flow-1",
                "device_id": "laptop",
                "generator_config_id": "cfg-1",
                "label": "interactive",
                "protocol": "udp",
            },
            {
                "flow_id": "flow-2",
                "device_id": "tv1",
                "generator_config_id": "cfg-1",
                "label": "streaming",
                "protocol": "tcp",
            },
        ])

        self.write_events([
            ("flow-1", 1_000_000_000, "outbound", 100),
            ("flow-1", 1_100_000_000, "inbound", 200),
            ("flow-1", 1_500_000_000, "outbound", 300),
            ("flow-1", 3_000_000_000, "inbound", 400),
            ("flow-2", 2_000_000_000, "inbound", 500),
            ("flow-2", 2_200_000_000, "inbound", 600),
            ("flow-2", 8_000_000_000, "outbound", 700),
        ])

    def tearDown(self):
        self.temp_dir.cleanup()

    def write_flows(self, rows):
        fields = [
            "flow_id",
            "device_id",
            "generator_config_id",
            "label",
            "protocol",
        ]

        with self.flows_csv.open("w", newline="") as handle:
            writer = csv.DictWriter(handle, fieldnames=fields)
            writer.writeheader()
            writer.writerows(rows)

    def write_events(self, rows, path=None):
        path = path or self.events_csv

        fields = [
            "flow_id",
            "timestamp_ns",
            "direction",
            "packet_size",
        ]

        with path.open("w", newline="") as handle:
            writer = csv.DictWriter(handle, fieldnames=fields)
            writer.writeheader()

            for flow_id, timestamp, direction, packet_size in rows:
                writer.writerow({
                    "flow_id": flow_id,
                    "timestamp_ns": timestamp,
                    "direction": direction,
                    "packet_size": packet_size,
                })

    def read_output(self):
        with self.output_csv.open(newline="") as handle:
            return list(csv.DictReader(handle))

    def test_default_observation_ages_include_one_two_five_and_ten_seconds(self):
        summary = extract_early_features(
            self.flows_csv,
            self.events_csv,
            self.output_csv,
        )

        self.assertEqual(
            summary["eligible_flows_by_age"],
            {
                "1.0": 2,
                "2.0": 2,
                "5.0": 2,
                "10.0": 2,
            },
        )

        self.assertEqual(summary["output_rows"], 8)

    def test_extracts_features_for_each_observation_age(self):
        summary = extract_early_features(
            self.flows_csv,
            self.events_csv,
            self.output_csv,
            ages_s=[1, 2, 5],
        )

        rows = self.read_output()

        self.assertEqual(summary["input_flows"], 2)
        self.assertEqual(summary["output_rows"], 6)

        self.assertEqual(
            summary["eligible_flows_by_age"],
            {"1.0": 2, "2.0": 2, "5.0": 2},
        )

        self.assertEqual(
            summary["excluded_flows_by_age"],
            {"1.0": 0, "2.0": 0, "5.0": 0},
        )

        self.assertEqual(len(rows), summary["output_rows"])

    def test_output_has_expected_columns_and_metadata(self):
        extract_early_features(
            self.flows_csv,
            self.events_csv,
            self.output_csv,
            ages_s=[1],
        )

        with self.output_csv.open(newline="") as handle:
            reader = csv.DictReader(handle)
            self.assertEqual(
                reader.fieldnames,
                list(EARLY_FEATURE_FIELDS),
            )
            rows = list(reader)

        self.assertEqual(len(rows), 2)

        by_flow = {row["flow_id"]: row for row in rows}

        self.assertEqual(by_flow["flow-1"]["label"], "interactive")
        self.assertEqual(by_flow["flow-1"]["device_id"], "laptop")
        self.assertEqual(by_flow["flow-1"]["protocol"], "udp")

        self.assertEqual(by_flow["flow-2"]["label"], "streaming")
        self.assertEqual(by_flow["flow-2"]["device_id"], "tv1")
        self.assertEqual(by_flow["flow-2"]["protocol"], "tcp")

    def test_model_feature_allowlist_excludes_identifiers_and_labels(self):
        banned_fields = {
            "flow_id",
            "device_id",
            "generator_config_id",
            "label",
            "duration_s",
            "total_packets",
            "total_bytes",
            "source_ip",
            "destination_ip",
            "source_port",
            "destination_port",
        }

        self.assertTrue(MODEL_FEATURE_FIELDS)
        self.assertTrue(
            set(MODEL_FEATURE_FIELDS).issubset(EARLY_FEATURE_FIELDS)
        )
        self.assertTrue(
            set(MODEL_FEATURE_FIELDS).isdisjoint(banned_fields)
        )

        # Protocol is an explicitly permitted predictor.
        self.assertIn("protocol", MODEL_FEATURE_FIELDS)

    def test_features_use_only_packets_inside_observation_window(self):
        extract_early_features(
            self.flows_csv,
            self.events_csv,
            self.output_csv,
            ages_s=[1],
        )

        rows = {
            row["flow_id"]: row
            for row in self.read_output()
        }

        flow = rows["flow-1"]

        self.assertEqual(int(flow["packet_count"]), 3)
        self.assertAlmostEqual(float(flow["packet_size_mean"]), 200.0)
        self.assertAlmostEqual(
            float(flow["packet_size_std"]),
            81.64965809277261,
        )
        self.assertAlmostEqual(float(flow["inter_arrival_mean"]), 0.25)
        self.assertAlmostEqual(float(flow["inter_arrival_std"]), 0.15)
        self.assertAlmostEqual(float(flow["bytes_per_second"]), 600.0)
        self.assertAlmostEqual(float(flow["packets_per_second"]), 3.0)
        self.assertAlmostEqual(float(flow["direction_ratio"]), 2 / 3)

    def test_packet_exactly_at_observation_boundary_is_included(self):
        self.write_events([
            ("flow-1", 1_000_000_000, "outbound", 100),
            ("flow-1", 2_000_000_000, "inbound", 200),
            ("flow-2", 2_000_000_000, "inbound", 500),
            ("flow-2", 3_000_000_000, "outbound", 600),
        ])

        extract_early_features(
            self.flows_csv,
            self.events_csv,
            self.output_csv,
            ages_s=[1],
        )

        rows = {
            row["flow_id"]: row
            for row in self.read_output()
        }

        self.assertEqual(int(rows["flow-1"]["packet_count"]), 2)
        self.assertEqual(int(rows["flow-2"]["packet_count"]), 2)

    def test_equal_packet_timestamps_are_handled_correctly(self):
        self.write_events([
            ("flow-1", 1_000_000_000, "outbound", 100),
            ("flow-1", 1_000_000_000, "inbound", 200),
            ("flow-1", 1_500_000_000, "outbound", 300),
            ("flow-2", 2_000_000_000, "inbound", 500),
            ("flow-2", 2_000_000_000, "outbound", 600),
        ])

        extract_early_features(
            self.flows_csv,
            self.events_csv,
            self.output_csv,
            ages_s=[1],
        )

        rows = {
            row["flow_id"]: row
            for row in self.read_output()
        }

        flow = rows["flow-1"]

        self.assertEqual(int(flow["packet_count"]), 3)
        self.assertAlmostEqual(float(flow["inter_arrival_mean"]), 0.25)
        self.assertAlmostEqual(float(flow["inter_arrival_std"]), 0.25)

    def test_out_of_order_packet_events_are_sorted_chronologically(self):
        self.write_events([
            ("flow-1", 1_500_000_000, "outbound", 300),
            ("flow-1", 1_000_000_000, "outbound", 100),
            ("flow-1", 1_100_000_000, "inbound", 200),
            ("flow-2", 2_200_000_000, "inbound", 600),
            ("flow-2", 2_000_000_000, "inbound", 500),
        ])

        extract_early_features(
            self.flows_csv,
            self.events_csv,
            self.output_csv,
            ages_s=[1],
        )

        rows = {
            row["flow_id"]: row
            for row in self.read_output()
        }

        flow = rows["flow-1"]

        self.assertEqual(int(flow["packet_count"]), 3)
        self.assertAlmostEqual(float(flow["packet_size_mean"]), 200.0)
        self.assertAlmostEqual(float(flow["inter_arrival_mean"]), 0.25)

    def test_packets_after_observation_age_do_not_change_features(self):
        baseline_events = [
            ("flow-1", 1_000_000_000, "outbound", 100),
            ("flow-1", 1_100_000_000, "inbound", 200),
            ("flow-1", 1_500_000_000, "outbound", 300),
            ("flow-1", 3_000_000_000, "inbound", 400),
            ("flow-2", 2_000_000_000, "inbound", 500),
            ("flow-2", 2_200_000_000, "inbound", 600),
            ("flow-2", 8_000_000_000, "outbound", 700),
        ]

        self.write_events(baseline_events)

        extract_early_features(
            self.flows_csv,
            self.events_csv,
            self.output_csv,
            ages_s=[1],
        )

        baseline_rows = self.read_output()

        modified_events = baseline_events + [
            ("flow-1", 20_000_000_000, "inbound", 9999),
            ("flow-1", 30_000_000_000, "outbound", 8888),
            ("flow-2", 40_000_000_000, "outbound", 7777),
        ]

        self.write_events(modified_events)

        extract_early_features(
            self.flows_csv,
            self.events_csv,
            self.output_csv,
            ages_s=[1],
        )

        modified_rows = self.read_output()

        self.assertEqual(baseline_rows, modified_rows)

    def test_short_flows_are_excluded_and_counted(self):
        self.write_events([
            ("flow-1", 1_000_000_000, "outbound", 100),
            ("flow-2", 2_000_000_000, "inbound", 500),
        ])

        summary = extract_early_features(
            self.flows_csv,
            self.events_csv,
            self.output_csv,
            ages_s=[1],
            min_packets=2,
        )

        self.assertEqual(summary["output_rows"], 0)
        self.assertEqual(
            summary["eligible_flows_by_age"],
            {"1.0": 0},
        )
        self.assertEqual(
            summary["excluded_flows_by_age"],
            {"1.0": 2},
        )
        self.assertEqual(self.read_output(), [])

    def test_custom_minimum_packet_count_is_respected(self):
        summary = extract_early_features(
            self.flows_csv,
            self.events_csv,
            self.output_csv,
            ages_s=[1],
            min_packets=3,
        )

        self.assertEqual(summary["output_rows"], 1)
        self.assertEqual(
            summary["eligible_flows_by_age"],
            {"1.0": 1},
        )
        self.assertEqual(
            summary["excluded_flows_by_age"],
            {"1.0": 1},
        )

    def test_flows_without_packet_events_are_excluded(self):
        self.write_events([
            ("flow-1", 1_000_000_000, "outbound", 100),
            ("flow-1", 1_100_000_000, "inbound", 200),
        ])

        summary = extract_early_features(
            self.flows_csv,
            self.events_csv,
            self.output_csv,
            ages_s=[1],
        )

        self.assertEqual(summary["eligible_flows_by_age"]["1.0"], 1)
        self.assertEqual(summary["excluded_flows_by_age"]["1.0"], 1)

    def test_unknown_packet_event_flow_id_is_rejected(self):
        self.write_events([
            ("unknown-flow", 1_000_000_000, "outbound", 100),
        ])

        with self.assertRaisesRegex(ValueError, "unknown flow ID"):
            extract_early_features(
                self.flows_csv,
                self.events_csv,
                self.output_csv,
                ages_s=[1],
            )

    def test_invalid_packet_direction_is_rejected(self):
        self.write_events([
            ("flow-1", 1_000_000_000, "sideways", 100),
        ])

        with self.assertRaisesRegex(ValueError, "Invalid direction"):
            extract_early_features(
                self.flows_csv,
                self.events_csv,
                self.output_csv,
                ages_s=[1],
            )

    def test_non_finite_packet_timestamp_is_rejected(self):
        self.write_events([
            ("flow-1", "nan", "outbound", 100),
        ])

        with self.assertRaisesRegex(
            ValueError,
            "Non-finite timestamp_ns",
        ):
            extract_early_features(
                self.flows_csv,
                self.events_csv,
                self.output_csv,
                ages_s=[1],
            )

    def test_zero_packet_size_is_rejected(self):
        self.write_events([
            ("flow-1", 1_000_000_000, "outbound", 0),
        ])

        with self.assertRaisesRegex(
            ValueError,
            "packet_size must be >= 1",
        ):
            extract_early_features(
                self.flows_csv,
                self.events_csv,
                self.output_csv,
                ages_s=[1],
            )

    def test_invalid_observation_ages_are_rejected(self):
        for ages in ([], [0], [-1], [float("nan")], [1, 1]):
            with self.subTest(ages=ages):
                with self.assertRaises(ValueError):
                    extract_early_features(
                        self.flows_csv,
                        self.events_csv,
                        self.output_csv,
                        ages_s=ages,
                    )

    def test_minimum_packet_count_must_be_at_least_two(self):
        with self.assertRaisesRegex(
            ValueError,
            "min_packets must be at least 2",
        ):
            extract_early_features(
                self.flows_csv,
                self.events_csv,
                self.output_csv,
                ages_s=[1],
                min_packets=1,
            )

    def test_duplicate_flow_ids_are_rejected(self):
        self.write_flows([
            {
                "flow_id": "flow-1",
                "device_id": "laptop",
                "generator_config_id": "cfg-1",
                "label": "interactive",
                "protocol": "udp",
            },
            {
                "flow_id": "flow-1",
                "device_id": "tv1",
                "generator_config_id": "cfg-1",
                "label": "streaming",
                "protocol": "tcp",
            },
        ])

        with self.assertRaisesRegex(ValueError, "Duplicate flow_id"):
            extract_early_features(
                self.flows_csv,
                self.events_csv,
                self.output_csv,
                ages_s=[1],
            )

    def test_missing_required_packet_event_column_is_rejected(self):
        self.events_csv.write_text(
            "flow_id,timestamp_ns,direction\n"
            "flow-1,1000000000,outbound\n"
        )

        with self.assertRaisesRegex(
            ValueError,
            "Missing required columns",
        ):
            extract_early_features(
                self.flows_csv,
                self.events_csv,
                self.output_csv,
                ages_s=[1],
            )


if __name__ == "__main__":
    unittest.main()
