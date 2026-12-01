
import csv
import tempfile
import unittest
from pathlib import Path

from experiments.datasets.audit import audit_csv_integrity
from experiments.datasets.collect import EXPECTED_COLUMNS
from experiments.datasets.schema import DatasetPlan


def make_test_plan() -> DatasetPlan:
    """Create a small plan with both single- and multi-transport labels."""

    return DatasetPlan.model_validate({
        "name": "audit-test-plan",
        "configs": [
            {
                "config_id": "cfg-test-1",
                "seed": 1001,
                "modem_rate": "100mbit",
                "capture_duration_s": 10,
                "streams": [
                    {
                        "id": "call-udp",
                        "device_id": "call",
                        "label": "interactive",
                        "kind": "udp_dataset",
                        "rate": 50,
                        "duration_s": 5,
                    },
                    {
                        "id": "call-tcp",
                        "device_id": "call",
                        "label": "interactive",
                        "kind": "tcp_messages",
                        "rate": 20,
                        "duration_s": 5,
                    },
                    {
                        "id": "game-1",
                        "device_id": "game",
                        "label": "gaming",
                        "kind": "udp_dataset",
                        "rate": 40,
                        "duration_s": 5,
                    },
                ],
            },
            {
                "config_id": "cfg-test-2",
                "seed": 1002,
                "modem_rate": "50mbit",
                "capture_duration_s": 12,
                "streams": [
                    {
                        "id": "tv-http",
                        "device_id": "tv1",
                        "label": "streaming",
                        "kind": "http_chunks",
                        "duration_s": 5,
                        "min_chunk_bytes": 1000,
                        "max_chunk_bytes": 2000,
                        "min_interval_s": 0.2,
                        "max_interval_s": 0.4,
                    },
                    {
                        "id": "tv-udp",
                        "device_id": "tv1",
                        "label": "streaming",
                        "kind": "udp_chunks",
                        "duration_s": 5,
                        "chunk_bytes": 10000,
                        "chunk_interval_s": 1.0,
                    },
                    {
                        "id": "bulk-tcp",
                        "device_id": "bulk",
                        "label": "bulk",
                        "kind": "iperf3_tcp",
                        "direction": "upload",
                        "streams": 1,
                    },
                    {
                        "id": "bulk-udp",
                        "device_id": "bulk",
                        "label": "bulk",
                        "kind": "udp_chunks",
                        "duration_s": 5,
                        "rate_mbps": 5.0,
                    },
                ],
            },
        ],
    })


def make_valid_row(
    flow_id: str,
    config_id: str,
    label: str,
    device_id: str | None = None,
    protocol: str | None = None,
) -> dict[str, str]:
    """Create one valid synthetic flow record."""

    default_devices = {
        "interactive": "call",
        "gaming": "game",
        "streaming": "tv1",
        "bulk": "bulk",
    }

    if device_id is None:
        device_id = default_devices.get(label, "call")

    if protocol is None:
        protocol = (
            "udp" if label in ("interactive", "gaming") else "tcp"
        )

    return {
        "flow_id": flow_id,
        "device_id": device_id,
        "generator_config_id": config_id,
        "label": label,
        "protocol": protocol,
        "packet_size_mean": "160.0",
        "packet_size_std": "10.0",
        "inter_arrival_mean": "0.02",
        "inter_arrival_std": "0.005",
        "duration_s": "2.0",
        "bytes_per_second": "8000.0",
        "packets_per_second": "50.0",
        "direction_ratio": "0.5",
    }


class DatasetAuditTests(unittest.TestCase):

    def setUp(self):
        self.temp_dir = tempfile.TemporaryDirectory()
        self.temp_path = Path(self.temp_dir.name)
        self.csv_path = self.temp_path / "flows.csv"
        self.plan = make_test_plan()

    def tearDown(self):
        self.temp_dir.cleanup()

    def write_csv(self, rows):
        with self.csv_path.open(
            "w",
            newline="",
            encoding="utf-8",
        ) as handle:
            writer = csv.DictWriter(
                handle,
                fieldnames=EXPECTED_COLUMNS,
            )
            writer.writeheader()
            writer.writerows(rows)

    def test_valid_dataset_passes_integrity_audit(self):
        rows = [
            make_valid_row("flow-1", "cfg-test-1", "interactive"),
            make_valid_row("flow-2", "cfg-test-1", "gaming"),
            make_valid_row("flow-3", "cfg-test-2", "streaming"),
            make_valid_row("flow-4", "cfg-test-2", "bulk"),
        ]

        self.write_csv(rows)
        report = audit_csv_integrity(self.csv_path, self.plan)

        self.assertTrue(report["valid"])
        self.assertEqual(report["total_rows"], 4)
        self.assertEqual(report["valid_rows"], 4)

        self.assertEqual(
            report["class_balance"]["counts"],
            {
                "interactive": 1,
                "gaming": 1,
                "streaming": 1,
                "bulk": 1,
            },
        )

        self.assertEqual(
            report["config_counts"],
            {
                "cfg-test-1": 2,
                "cfg-test-2": 2,
            },
        )

    def test_valid_tcp_interactive_crossover_is_accepted(self):
        row = make_valid_row(
            "flow-1",
            "cfg-test-1",
            "interactive",
            protocol="tcp",
        )

        self.write_csv([row])
        report = audit_csv_integrity(self.csv_path, self.plan)

        self.assertTrue(report["valid"])
        self.assertEqual(report["valid_rows"], 1)

    def test_valid_udp_streaming_crossover_is_accepted(self):
        row = make_valid_row(
            "flow-1",
            "cfg-test-2",
            "streaming",
            protocol="udp",
        )

        self.write_csv([row])
        report = audit_csv_integrity(self.csv_path, self.plan)

        self.assertTrue(report["valid"])
        self.assertEqual(report["valid_rows"], 1)

    def test_valid_udp_bulk_crossover_is_accepted(self):
        row = make_valid_row(
            "flow-1",
            "cfg-test-2",
            "bulk",
            protocol="udp",
        )

        self.write_csv([row])
        report = audit_csv_integrity(self.csv_path, self.plan)

        self.assertTrue(report["valid"])
        self.assertEqual(report["valid_rows"], 1)

    def test_unconfigured_protocol_is_rejected(self):
        row = make_valid_row(
            "flow-1",
            "cfg-test-1",
            "gaming",
            protocol="tcp",
        )

        self.write_csv([row])
        report = audit_csv_integrity(self.csv_path, self.plan)

        self.assertFalse(report["valid"])
        self.assertEqual(report["valid_rows"], 0)
        self.assertTrue(
            any("protocol" in error and "not configured" in error
                for error in report["errors"])
        )

    def test_duplicate_flow_id_is_rejected(self):
        rows = [
            make_valid_row("flow-1", "cfg-test-1", "interactive"),
            make_valid_row("flow-1", "cfg-test-1", "gaming"),
        ]

        self.write_csv(rows)
        report = audit_csv_integrity(self.csv_path, self.plan)

        self.assertFalse(report["valid"])
        self.assertEqual(report["valid_rows"], 1)
        self.assertTrue(
            any("duplicate flow_id" in error for error in report["errors"])
        )

    def test_negative_numeric_value_is_rejected(self):
        row = make_valid_row("flow-1", "cfg-test-1", "interactive")
        row["direction_ratio"] = "-0.2"

        self.write_csv([row])
        report = audit_csv_integrity(self.csv_path, self.plan)

        self.assertFalse(report["valid"])
        self.assertEqual(
            report["numeric_invalid_counts"]["direction_ratio"],
            1,
        )

    def test_direction_ratio_above_one_is_rejected(self):
        row = make_valid_row("flow-1", "cfg-test-1", "interactive")
        row["direction_ratio"] = "1.2"

        self.write_csv([row])
        report = audit_csv_integrity(self.csv_path, self.plan)

        self.assertFalse(report["valid"])
        self.assertEqual(
            report["numeric_invalid_counts"]["direction_ratio"],
            1,
        )

    def test_non_finite_numeric_value_is_rejected(self):
        row = make_valid_row("flow-1", "cfg-test-1", "interactive")
        row["duration_s"] = "nan"

        self.write_csv([row])
        report = audit_csv_integrity(self.csv_path, self.plan)

        self.assertFalse(report["valid"])
        self.assertEqual(
            report["numeric_invalid_counts"]["duration_s"],
            1,
        )

    def test_missing_field_is_rejected(self):
        row = make_valid_row("flow-1", "cfg-test-1", "interactive")
        del row["duration_s"]

        self.write_csv([row])
        report = audit_csv_integrity(self.csv_path, self.plan)

        self.assertFalse(report["valid"])
        self.assertEqual(report["valid_rows"], 0)
        self.assertTrue(
            any("missing fields" in error for error in report["errors"])
        )

    def test_extra_csv_field_is_rejected(self):
        self.write_csv([])

        row = make_valid_row("flow-1", "cfg-test-1", "interactive")

        with self.csv_path.open(
            "a",
            newline="",
            encoding="utf-8",
        ) as handle:
            writer = csv.writer(handle)
            writer.writerow(
                [row[field] for field in EXPECTED_COLUMNS]
                + ["unexpected-value"]
            )

        report = audit_csv_integrity(self.csv_path, self.plan)

        self.assertFalse(report["valid"])
        self.assertEqual(report["valid_rows"], 0)
        self.assertTrue(
            any("extra fields" in error for error in report["errors"])
        )

    def test_non_numeric_feature_is_rejected(self):
        row = make_valid_row("flow-1", "cfg-test-1", "interactive")
        row["packet_size_mean"] = "not-a-number"

        self.write_csv([row])
        report = audit_csv_integrity(self.csv_path, self.plan)

        self.assertFalse(report["valid"])
        self.assertEqual(report["valid_rows"], 0)
        self.assertEqual(
            report["numeric_invalid_counts"]["packet_size_mean"],
            1,
        )

    def test_unknown_device_id_is_rejected(self):
        row = make_valid_row("flow-1", "cfg-test-1", "interactive")
        row["device_id"] = "unknown-device"

        self.write_csv([row])
        report = audit_csv_integrity(self.csv_path, self.plan)

        self.assertFalse(report["valid"])
        self.assertEqual(report["valid_rows"], 0)
        self.assertTrue(
            any("device_id" in error for error in report["errors"])
        )

    def test_unknown_config_id_is_rejected(self):
        row = make_valid_row("flow-1", "cfg-test-1", "interactive")
        row["generator_config_id"] = "cfg-unknown"

        self.write_csv([row])
        report = audit_csv_integrity(self.csv_path, self.plan)

        self.assertFalse(report["valid"])
        self.assertEqual(report["valid_rows"], 0)
        self.assertTrue(
            any("generator_config_id" in error for error in report["errors"])
        )

    def test_unknown_traffic_label_is_rejected(self):
        row = make_valid_row("flow-1", "cfg-test-1", "interactive")
        row["label"] = "unknown-label"

        self.write_csv([row])
        report = audit_csv_integrity(self.csv_path, self.plan)

        self.assertFalse(report["valid"])
        self.assertEqual(report["valid_rows"], 0)
        self.assertTrue(
            any("label" in error for error in report["errors"])
        )

    def test_unconfigured_device_label_combination_is_rejected(self):
        row = make_valid_row(
            "flow-1",
            "cfg-test-1",
            "bulk",
            device_id="call",
        )

        self.write_csv([row])
        report = audit_csv_integrity(self.csv_path, self.plan)

        self.assertFalse(report["valid"])
        self.assertEqual(report["valid_rows"], 0)
        self.assertTrue(
            any(
                "device/label combination" in error
                for error in report["errors"]
            )
        )

    def test_protocol_class_distribution_is_reported(self):
        rows = [
            make_valid_row("f1", "cfg-test-1", "interactive"),
            make_valid_row("f2", "cfg-test-1", "interactive", protocol="tcp"),
            make_valid_row("f3", "cfg-test-1", "gaming"),
            make_valid_row("f4", "cfg-test-2", "streaming"),
            make_valid_row("f5", "cfg-test-2", "bulk"),
        ]

        self.write_csv(rows)
        report = audit_csv_integrity(self.csv_path, self.plan)

        self.assertEqual(
            report["protocol_class_counts"]["udp"]["interactive"],
            1,
        )
        self.assertEqual(
            report["protocol_class_counts"]["tcp"]["interactive"],
            1,
        )
        self.assertEqual(
            report["protocol_class_counts"]["tcp"]["bulk"],
            1,
        )

    def test_device_class_distribution_is_reported(self):
        rows = [
            make_valid_row("f1", "cfg-test-1", "interactive"),
            make_valid_row("f2", "cfg-test-1", "gaming"),
            make_valid_row("f3", "cfg-test-2", "streaming"),
            make_valid_row(
                "f4", "cfg-test-2", "bulk", device_id="bulk"
            ),
        ]

        self.write_csv(rows)
        report = audit_csv_integrity(self.csv_path, self.plan)

        self.assertEqual(
            report["device_class_counts"]["call"]["interactive"],
            1,
        )
        self.assertEqual(
            report["device_class_counts"]["game"]["gaming"],
            1,
        )

    def test_protocol_device_class_joint_counts_are_reported(self):
        rows = [
            make_valid_row("f1", "cfg-test-1", "interactive"),
            make_valid_row("f2", "cfg-test-1", "interactive", protocol="tcp"),
            make_valid_row("f3", "cfg-test-2", "streaming"),
        ]

        self.write_csv(rows)
        report = audit_csv_integrity(self.csv_path, self.plan)

        self.assertEqual(
            report["protocol_device_class_counts"]["udp"]["call"]["interactive"],
            1,
        )
        self.assertEqual(
            report["protocol_device_class_counts"]["tcp"]["call"]["interactive"],
            1,
        )

    def test_run_identity_is_reported_as_unavailable_when_absent(self):
        rows = [
            make_valid_row("f1", "cfg-test-1", "interactive"),
            make_valid_row("f2", "cfg-test-1", "gaming"),
        ]

        self.write_csv(rows)
        report = audit_csv_integrity(self.csv_path, self.plan)

        self.assertFalse(report["run_identity"]["available"])
        self.assertIsNone(report["run_identity"]["config_to_run_cardinality"])
        self.assertIsNone(report["run_identity"]["run_to_config_cardinality"])

    def test_ml_feature_policy_is_reported(self):
        self.write_csv([
            make_valid_row("f1", "cfg-test-1", "interactive"),
        ])

        report = audit_csv_integrity(self.csv_path, self.plan)

        self.assertIn("protocol", report["ml_feature_policy"]["allowed"])
        self.assertNotIn("device_id", report["ml_feature_policy"]["allowed"])
        self.assertIn("device_id", report["ml_feature_policy"]["excluded"])
        self.assertIn("duration_s", report["ml_feature_policy"]["excluded"])
        self.assertIn("label", report["ml_feature_policy"]["target"])

    def test_ml_limitations_do_not_fail_integrity_audit(self):
        self.write_csv([
            make_valid_row("f1", "cfg-test-1", "interactive"),
        ])

        report = audit_csv_integrity(self.csv_path, self.plan)

        self.assertTrue(report["valid"])
        self.assertIn("limitations", report["ml_assessment"])
        self.assertIn(
            "run_id is absent",
            report["ml_assessment"]["limitations"],
        )


if __name__ == "__main__":
    unittest.main()
