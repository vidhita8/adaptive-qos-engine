
import unittest

import numpy as np

from experiments.ml.validation import (
    iter_loco_splits,
    run_loco_baselines,
)


class TestLOCOSplits(unittest.TestCase):
    @staticmethod
    def make_data():
        rng = np.random.default_rng(42)

        X = rng.normal(size=(24, 7))
        y = np.asarray(
            ["interactive", "gaming", "streaming", "bulk"] * 6
        )
        groups = np.repeat(
            ["cfg-01", "cfg-02", "cfg-03", "cfg-04"],
            6,
        )

        return X, y, groups

    def test_creates_one_fold_per_configuration(self):
        X, y, groups = self.make_data()

        splits = list(iter_loco_splits(X, y, groups))

        self.assertEqual(len(splits), 4)
        self.assertEqual(
            {split.validation_config for split in splits},
            {"cfg-01", "cfg-02", "cfg-03", "cfg-04"},
        )

    def test_training_and_validation_configs_are_disjoint(self):
        X, y, groups = self.make_data()

        for split in iter_loco_splits(X, y, groups):
            self.assertFalse(
                set(split.train_configs)
                & {split.validation_config}
            )

            train_configs = set(groups[split.train_indices])
            validation_configs = set(groups[split.validation_indices])

            self.assertFalse(train_configs & validation_configs)
            self.assertEqual(validation_configs, {split.validation_config})

    def test_each_row_is_validation_data_exactly_once(self):
        X, y, groups = self.make_data()

        validation_indices = np.concatenate(
            [
                split.validation_indices
                for split in iter_loco_splits(X, y, groups)
            ]
        )

        np.testing.assert_array_equal(
            np.sort(validation_indices),
            np.arange(len(y)),
        )

    def test_training_and_validation_runs_are_disjoint(self):
        X, y, groups = self.make_data()

        # Each run belongs to exactly one configuration.
        run_ids = np.asarray(
            [
                f"{config}-run-{index // 2}"
                for index, config in enumerate(groups)
            ]
        )

        for split in iter_loco_splits(X, y, groups, run_ids):
            train_runs = set(run_ids[split.train_indices])
            validation_runs = set(run_ids[split.validation_indices])

            self.assertFalse(train_runs & validation_runs)

    def test_rejects_run_id_overlap_across_configurations(self):
        X, y, groups = self.make_data()

        run_ids = np.asarray(
            [f"run-{index}" for index in range(len(y))]
        )

        # Deliberately place the same run ID in two configurations.
        run_ids[0] = "shared-run"
        run_ids[6] = "shared-run"

        with self.assertRaisesRegex(ValueError, "run ID belongs to"):
            list(iter_loco_splits(X, y, groups, run_ids))

    def test_rejects_mismatched_run_ids(self):
        X, y, groups = self.make_data()

        with self.assertRaises(ValueError):
            list(iter_loco_splits(X, y, groups, np.asarray(["run-1"])))

    def test_rejects_single_configuration(self):
        X, y, _ = self.make_data()
        groups = np.repeat("cfg-01", len(y))

        with self.assertRaises(ValueError):
            list(iter_loco_splits(X, y, groups))

    def test_rejects_mismatched_input_lengths(self):
        X, y, groups = self.make_data()

        with self.assertRaises(ValueError):
            list(iter_loco_splits(X, y[:-1], groups))

    def test_rejects_non_finite_features(self):
        X, y, groups = self.make_data()
        X[0, 0] = np.nan

        with self.assertRaises(ValueError):
            list(iter_loco_splits(X, y, groups))


class TestLOCOBaselinePredictions(unittest.TestCase):
    @staticmethod
    def make_data():
        centers = {
            "interactive": [120, 60, 0.012, 0.013, 10000, 85, 0.50],
            "gaming": [110, 55, 0.008, 0.018, 14000, 130, 0.50],
            "streaming": [775, 710, 0.001, 0.007, 780000, 1000, 0.48],
            "bulk": [815, 710, 0.002, 0.011, 490000, 620, 0.47],
        }

        rows = []
        labels = []
        groups = []

        for config_index in range(4):
            config_id = f"cfg-{config_index + 1:02d}"

            for label, center in centers.items():
                for offset in (-1.0, 0.0, 1.0):
                    rows.append(
                        np.asarray(center, dtype=float) + offset
                    )
                    labels.append(label)
                    groups.append(config_id)

        return (
            np.asarray(rows),
            np.asarray(labels),
            np.asarray(groups),
        )

    def test_generates_predictions_for_every_row(self):
        X, y, groups = self.make_data()

        result = run_loco_baselines(X, y, groups)

        self.assertEqual(len(result.flow_indices), len(y))
        self.assertEqual(len(result.majority_predictions), len(y))
        self.assertEqual(len(result.rule_predictions), len(y))
        self.assertEqual(len(result.true_labels), len(y))
        self.assertEqual(len(result.validation_configs), len(y))

    def test_rule_baseline_predicts_separable_classes(self):
        X, y, groups = self.make_data()

        result = run_loco_baselines(X, y, groups)

        np.testing.assert_array_equal(result.rule_predictions, y)

    def test_predictions_are_assigned_to_correct_validation_configs(self):
        X, y, groups = self.make_data()

        result = run_loco_baselines(X, y, groups)

        np.testing.assert_array_equal(
            result.validation_configs,
            groups,
        )

    def test_rejects_protocol_included_feature_matrix(self):
        X, y, groups = self.make_data()
        X_with_protocol = np.column_stack(
            [np.zeros(len(X)), X]
        )

        with self.assertRaises(ValueError):
            run_loco_baselines(X_with_protocol, y, groups)


if __name__ == "__main__":
    unittest.main()
