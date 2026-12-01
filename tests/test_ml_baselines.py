
import unittest

import numpy as np

from experiments.datasets.schema import TRAFFIC_LABELS
from experiments.ml.baselines import MajorityClassifier, TrafficRuleClassifier


class TestMajorityClassifier(unittest.TestCase):
    def test_predicts_most_frequent_training_class(self):
        X = np.zeros((5, 2), dtype=float)
        y = np.asarray(
            ["gaming", "gaming", "interactive", "bulk", "gaming"]
        )

        model = MajorityClassifier().fit(X, y)

        predictions = model.predict(np.zeros((3, 2), dtype=float))

        self.assertEqual(model.most_frequent_class_, "gaming")
        np.testing.assert_array_equal(
            predictions,
            np.asarray(["gaming", "gaming", "gaming"]),
        )

    def test_ties_follow_canonical_label_order(self):
        X = np.zeros((4, 2), dtype=float)
        y = np.asarray(["gaming", "interactive", "bulk", "streaming"])

        model = MajorityClassifier().fit(X, y)

        self.assertEqual(model.most_frequent_class_, TRAFFIC_LABELS[0])

    def test_classes_contains_only_observed_training_classes(self):
        X = np.zeros((3, 2), dtype=float)
        y = np.asarray(["gaming", "gaming", "bulk"])

        model = MajorityClassifier().fit(X, y)

        np.testing.assert_array_equal(
            model.classes_,
            np.asarray(["gaming", "bulk"]),
        )

    def test_rejects_empty_training_data(self):
        with self.assertRaises(ValueError):
            MajorityClassifier().fit(
                np.empty((0, 2), dtype=float),
                np.asarray([], dtype=str),
            )

    def test_rejects_mismatched_rows(self):
        with self.assertRaises(ValueError):
            MajorityClassifier().fit(
                np.zeros((2, 2), dtype=float),
                np.asarray(["gaming"]),
            )

    def test_rejects_unknown_labels(self):
        with self.assertRaises(ValueError):
            MajorityClassifier().fit(
                np.zeros((1, 2), dtype=float),
                np.asarray(["unknown"]),
            )

    def test_requires_fit_before_prediction(self):
        with self.assertRaises(RuntimeError):
            MajorityClassifier().predict(np.zeros((1, 2), dtype=float))


class TestTrafficRuleClassifier(unittest.TestCase):
    @staticmethod
    def make_features():
        """Build examples with separable class medians."""

        centers = {
            "interactive": [120, 60, 0.012, 0.013, 10000, 85, 0.50],
            "gaming": [110, 55, 0.008, 0.018, 14000, 130, 0.50],
            "streaming": [775, 710, 0.001, 0.007, 780000, 1000, 0.48],
            "bulk": [815, 710, 0.002, 0.011, 490000, 620, 0.47],
        }

        rows = []
        labels = []

        for label in TRAFFIC_LABELS:
            center = np.asarray(centers[label], dtype=float)

            for offset in (-1.0, 0.0, 1.0):
                rows.append(center + offset)
                labels.append(label)

        return np.asarray(rows), np.asarray(labels)

    def test_predicts_all_four_separable_classes(self):
        X, y = self.make_features()

        model = TrafficRuleClassifier().fit(X, y)

        np.testing.assert_array_equal(model.predict(X), y)

    def test_learns_thresholds_from_training_data(self):
        X, y = self.make_features()

        model = TrafficRuleClassifier().fit(X, y)

        medians = {
            label: np.median(X[y == label], axis=0)
            for label in TRAFFIC_LABELS
        }

        expected_packet_size = (
            max(
                medians["interactive"][0],
                medians["gaming"][0],
            )
            + min(
                medians["streaming"][0],
                medians["bulk"][0],
            )
        ) / 2

        expected_packet_rate = (
            medians["interactive"][5] + medians["gaming"][5]
        ) / 2

        expected_byte_rate = (
            medians["bulk"][4] + medians["streaming"][4]
        ) / 2

        self.assertAlmostEqual(
            model.small_packet_threshold_,
            expected_packet_size,
        )
        self.assertAlmostEqual(
            model.gaming_packet_rate_threshold_,
            expected_packet_rate,
        )
        self.assertAlmostEqual(
            model.streaming_byte_rate_threshold_,
            expected_byte_rate,
        )

    def test_thresholds_change_when_training_data_changes(self):
        X, y = self.make_features()

        original = TrafficRuleClassifier().fit(X, y)

        changed = X.copy()
        changed[y == "gaming", 5] += 100
        updated = TrafficRuleClassifier().fit(changed, y)

        self.assertNotEqual(
            original.gaming_packet_rate_threshold_,
            updated.gaming_packet_rate_threshold_,
        )

    def test_requires_all_four_training_classes(self):
        X, y = self.make_features()
        mask = y != "bulk"

        with self.assertRaisesRegex(ValueError, "requires all four classes"):
            TrafficRuleClassifier().fit(X[mask], y[mask])

    def test_rejects_protocol_included_eight_feature_matrix(self):
        X, y = self.make_features()
        X_with_protocol = np.column_stack(
            [np.zeros(len(X), dtype=float), X]
        )

        with self.assertRaises(ValueError):
            TrafficRuleClassifier().fit(X_with_protocol, y)

    def test_rejects_wrong_feature_count_during_prediction(self):
        X, y = self.make_features()
        model = TrafficRuleClassifier().fit(X, y)

        with self.assertRaises(ValueError):
            model.predict(np.zeros((2, 8), dtype=float))

    def test_rejects_non_finite_training_features(self):
        X, y = self.make_features()
        X[0, 0] = np.nan

        with self.assertRaises(ValueError):
            TrafficRuleClassifier().fit(X, y)

    def test_rejects_non_finite_prediction_features(self):
        X, y = self.make_features()
        model = TrafficRuleClassifier().fit(X, y)

        invalid = np.zeros((1, 7), dtype=float)
        invalid[0, 0] = np.inf

        with self.assertRaises(ValueError):
            model.predict(invalid)

    def test_rejects_mismatched_rows(self):
        X, y = self.make_features()

        with self.assertRaises(ValueError):
            TrafficRuleClassifier().fit(X, y[:-1])

    def test_rejects_unknown_labels(self):
        X, y = self.make_features()
        y[0] = "unknown"

        with self.assertRaises(ValueError):
            TrafficRuleClassifier().fit(X, y)

    def test_requires_fit_before_prediction(self):
        with self.assertRaises(RuntimeError):
            TrafficRuleClassifier().predict(np.zeros((1, 7), dtype=float))


if __name__ == "__main__":
    unittest.main()
