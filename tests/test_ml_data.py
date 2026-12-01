
import csv
import tempfile
import unittest
from pathlib import Path

import numpy as np

from experiments.ml.data import (
    FEATURE_NAMES,
    load_exploratory_data,
)


FIELDNAMES = [
    "flow_id",
    "device_id",
    "generator_config_id",
    "label",
    "protocol",
    "packet_size_mean",
    "packet_size_std",
    "inter_arrival_mean",
    "inter_arrival_std",
    "duration_s",
    "bytes_per_second",
    "packets_per_second",
    "direction_ratio",
]


def make_row(
    flow_id="flow-1",
    config_id="cfg-1",
    label="interactive",
    protocol="udp",
):
    return {
        "flow_id": flow_id,
        "device_id": "call",
        "generator_config_id": config_id,
        "label": label,
        "protocol": protocol,
        "packet_size_mean": "120.0",
        "packet_size_std": "20.0",
        "inter_arrival_mean": "0.01",
        "inter_arrival_std": "0.002",
        "duration_s": "10.0",
        "bytes_per_second": "10000.0",
        "packets_per_second": "80.0",
        "direction_ratio": "0.5",
    }


class TestExploratoryDataLoader(unittest.TestCase):
    def write_csv(self, rows):
        temporary = tempfile.NamedTemporaryFile(
            mode="w",
            newline="",
            encoding="utf-8",
            suffix=".csv",
            delete=False,
        )
        self.addCleanup(Path(temporary.name).unlink, missing_ok=True)

        with temporary:
            writer = csv.DictWriter(
                temporary,
                fieldnames=FIELDNAMES,
            )
            writer.writeheader()
            writer.writerows(rows)

        return Path(temporary.name)

    def test_loads_features_labels_and_groups_separately(self):
        path = self.write_csv([
            make_row("flow-1", "cfg-1", "interactive", "udp"),
            make_row("flow-2", "cfg-2", "gaming", "udp"),
            make_row("flow-3", "cfg-3", "streaming", "tcp"),
            make_row("flow-4", "cfg-4", "bulk", "tcp"),
        ])

        data = load_exploratory_data(path)

        self.assertEqual(data.row_count, 4)
        self.assertEqual(data.feature_count, 8)
        self.assertEqual(data.config_count, 4)
        self.assertEqual(data.X.shape, (4, 8))
        self.assertEqual(data.y.tolist(), [
            "interactive",
            "gaming",
            "streaming",
            "bulk",
        ])
        self.assertEqual(data.groups.tolist(), [
            "cfg-1",
            "cfg-2",
            "cfg-3",
            "cfg-4",
        ])
        self.assertEqual(data.feature_names, FEATURE_NAMES)

    def test_identifiers_and_banned_fields_are_not_features(self):
        path = self.write_csv([make_row()])
        data = load_exploratory_data(path)

        self.assertNotIn("flow_id", data.feature_names)
        self.assertNotIn("device_id", data.feature_names)
        self.assertNotIn("generator_config_id", data.feature_names)
        self.assertNotIn("duration_s", data.feature_names)
        self.assertNotIn("label", data.feature_names)

    def test_protocol_ablation_removes_exactly_one_column(self):
        path = self.write_csv([make_row()])
        data = load_exploratory_data(path)

        without_protocol = data.without_protocol()

        self.assertEqual(without_protocol.shape, (1, 7))
        np.testing.assert_array_equal(
            without_protocol,
            data.X[:, 1:],
        )

    def test_protocol_encoding_is_consistent(self):
        path = self.write_csv([
            make_row("flow-1", protocol="tcp"),
            make_row("flow-2", protocol="udp"),
        ])

        data = load_exploratory_data(path)

        self.assertEqual(data.X[:, 0].tolist(), [0.0, 1.0])

    def test_duplicate_flow_ids_are_rejected(self):
        path = self.write_csv([
            make_row("duplicate"),
            make_row("duplicate"),
        ])

        with self.assertRaisesRegex(ValueError, "duplicate flow_id"):
            load_exploratory_data(path)

    def test_unknown_labels_are_rejected(self):
        path = self.write_csv([
            make_row(label="unknown"),
        ])

        with self.assertRaisesRegex(ValueError, "unknown label"):
            load_exploratory_data(path)

    def test_unknown_protocols_are_rejected(self):
        path = self.write_csv([
            make_row(protocol="icmp"),
        ])

        with self.assertRaisesRegex(ValueError, "unsupported protocol"):
            load_exploratory_data(path)

    def test_non_finite_features_are_rejected(self):
        row = make_row()
        row["bytes_per_second"] = "nan"
        path = self.write_csv([row])

        with self.assertRaisesRegex(ValueError, "non-finite"):
            load_exploratory_data(path)

    def test_missing_required_column_is_rejected(self):
        temporary = tempfile.NamedTemporaryFile(
            mode="w",
            newline="",
            encoding="utf-8",
            suffix=".csv",
            delete=False,
        )
        self.addCleanup(Path(temporary.name).unlink, missing_ok=True)

        with temporary:
            writer = csv.writer(temporary)
            writer.writerow(["flow_id", "label"])

        with self.assertRaisesRegex(ValueError, "missing required columns"):
            load_exploratory_data(Path(temporary.name))

    def test_empty_dataset_is_rejected(self):
        path = self.write_csv([])

        with self.assertRaisesRegex(ValueError, "no flow rows"):
            load_exploratory_data(path)


if __name__ == "__main__":
    unittest.main()
