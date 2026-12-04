from types import SimpleNamespace
import tempfile
from pathlib import Path
import unittest
from unittest.mock import patch

import numpy as np

from experiments.ml.calibration import evaluate_cross_fitted_calibration
from experiments.ml.nested_calibration import (
    evaluate_nested_calibration,
    summarize_calibration,
)


class NestedCalibrationTest(unittest.TestCase):
    def test_outer_holdout_is_removed_before_generating_training_predictions(self):
        groups = np.repeat(["a", "b", "c", "d"], 2)
        labels = np.tile(["bulk", "gaming"], 4)
        features = np.repeat(np.arange(len(groups))[:, None], 7, axis=1)
        dataset = SimpleNamespace(
            groups=groups, y=labels, without_protocol=lambda: features
        )
        calls = []

        def evaluate(X, y, configurations, *args, **kwargs):
            indices = X[:, 0]
            np.testing.assert_array_equal(y, labels[indices])
            np.testing.assert_array_equal(configurations, groups[indices])
            calls.append(set(configurations))
            return SimpleNamespace(
                class_labels=np.array(["bulk", "gaming"]),
                probabilities=np.where(y[:, None] == ["bulk", "gaming"], 0.9, 0.1),
            )

        with tempfile.TemporaryDirectory() as temporary, patch(
            "experiments.ml.nested_calibration.run_nested_loco_evaluation",
            side_effect=evaluate,
        ) as evaluator:
            checkpoints = Path(temporary)
            results = evaluate_nested_calibration(dataset, checkpoints)
            self.assertEqual(len(list(checkpoints.glob("*.npz"))), len(np.unique(groups)) + 1)
            evaluator.reset_mock(side_effect=True)
            resumed = evaluate_nested_calibration(dataset, checkpoints)
            evaluator.assert_not_called()
            for method in results:
                np.testing.assert_array_equal(
                    results[method].probabilities, resumed[method].probabilities
                )
                self.assertEqual(results[method].thresholds, resumed[method].thresholds)

        all_groups = set(groups)
        self.assertEqual(calls, [all_groups] + [
            all_groups - {group} for group in sorted(all_groups)
        ])
        self.assertEqual(results["raw"].accepted_count, len(labels))

    def test_holdout_labels_do_not_change_its_threshold(self):
        classes = np.array(["bulk", "gaming"])
        groups = np.repeat(["a", "b", "c"], 4)
        labels = np.tile(["bulk", "gaming", "bulk", "gaming"], 3)
        probabilities = np.tile(
            [[0.96, 0.04], [0.04, 0.96], [0.75, 0.25], [0.7, 0.3]],
            (3, 1),
        )

        def evaluate(y):
            return evaluate_cross_fitted_calibration(
                y, probabilities, classes, groups,
                training_probabilities=lambda held_out: probabilities[groups != held_out],
            )

        changed = labels.copy()
        changed[:4] = changed[:4][::-1]
        original = evaluate(labels)
        modified = evaluate(changed)
        for method in original:
            self.assertIsNotNone(original[method].thresholds["a"])
            self.assertEqual(
                original[method].thresholds["a"], modified[method].thresholds["a"]
            )
            np.testing.assert_array_equal(
                original[method].accepted[:4], modified[method].accepted[:4]
            )

        raw = summarize_calibration(SimpleNamespace(y=labels, groups=groups), original)["raw"]
        self.assertEqual(raw["accepted_count"], 9)
        self.assertEqual(raw["accepted_correct_count"], 9)
        self.assertEqual(raw["accepted_precision_ci95"], [1.0, 1.0])
