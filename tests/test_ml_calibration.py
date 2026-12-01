
import unittest

import numpy as np

from experiments.ml.calibration import (
    CALIBRATION_METHODS,
    evaluate_cross_fitted_calibration,
    expected_calibration_error,
    multiclass_brier_score,
)


class TestCalibrationMetrics(unittest.TestCase):
    def setUp(self):
        self.classes = np.asarray(["bulk", "gaming", "interactive"])
        self.labels = np.asarray(
            ["bulk", "gaming", "interactive", "bulk"],
        )
        self.probabilities = np.asarray(
            [
                [0.8, 0.1, 0.1],
                [0.1, 0.8, 0.1],
                [0.1, 0.1, 0.8],
                [0.6, 0.2, 0.2],
            ],
            dtype=np.float64,
        )

    def test_perfect_predictions_have_zero_brier_score(self):
        score = multiclass_brier_score(
            self.labels,
            self.probabilities,
            self.classes,
        )

        self.assertGreaterEqual(score, 0.0)
        self.assertLessEqual(score, 2.0)

    def test_perfectly_calibrated_predictions_have_zero_ece(self):
        labels = np.asarray(["bulk", "gaming", "interactive", "bulk"])
        probabilities = np.asarray(
            [
                [1.0, 0.0, 0.0],
                [0.0, 1.0, 0.0],
                [0.0, 0.0, 1.0],
                [1.0, 0.0, 0.0],
            ],
        )

        score = expected_calibration_error(
            labels,
            probabilities,
            self.classes,
        )

        self.assertAlmostEqual(score, 0.0)

    def test_brier_score_is_non_negative(self):
        score = multiclass_brier_score(
            self.labels,
            self.probabilities,
            self.classes,
        )

        self.assertGreaterEqual(score, 0.0)

    def test_ece_rejects_invalid_bin_count(self):
        for n_bins in (0, -1, True, 1.5):
            with self.subTest(n_bins=n_bins):
                with self.assertRaises(ValueError):
                    expected_calibration_error(
                        self.labels,
                        self.probabilities,
                        self.classes,
                        n_bins=n_bins,
                    )


class TestCrossFittedCalibration(unittest.TestCase):
    def setUp(self):
        rng = np.random.default_rng(42)

        self.classes = np.asarray(
            ["bulk", "gaming", "interactive"],
            dtype=str,
        )

        labels = []
        probabilities = []
        groups = []

        for config_index in range(4):
            config_name = f"config-{config_index}"

            for class_index, class_name in enumerate(self.classes):
                for _ in range(30):
                    scores = rng.uniform(0.05, 0.25, size=3)
                    scores[class_index] += rng.uniform(0.5, 0.8)
                    scores /= scores.sum()

                    labels.append(class_name)
                    probabilities.append(scores)
                    groups.append(config_name)

        self.labels = np.asarray(labels, dtype=str)
        self.probabilities = np.asarray(
            probabilities,
            dtype=np.float64,
        )
        self.groups = np.asarray(groups, dtype=str)

    def test_returns_all_calibration_methods(self):
        results = evaluate_cross_fitted_calibration(
            self.labels,
            self.probabilities,
            self.classes,
            self.groups,
        )

        self.assertEqual(set(results), set(CALIBRATION_METHODS))

    def test_probability_shapes_are_preserved(self):
        results = evaluate_cross_fitted_calibration(
            self.labels,
            self.probabilities,
            self.classes,
            self.groups,
        )

        for result in results.values():
            with self.subTest(method=result.name):
                self.assertEqual(
                    result.probabilities.shape,
                    self.probabilities.shape,
                )
                self.assertTrue(
                    np.isfinite(result.probabilities).all()
                )

    def test_calibrated_probabilities_are_valid(self):
        results = evaluate_cross_fitted_calibration(
            self.labels,
            self.probabilities,
            self.classes,
            self.groups,
        )

        for result in results.values():
            with self.subTest(method=result.name):
                self.assertTrue(
                    np.all(result.probabilities >= 0.0)
                )
                self.assertTrue(
                    np.all(result.probabilities <= 1.0)
                )
                self.assertTrue(
                    np.allclose(
                        result.probabilities.sum(axis=1),
                        1.0,
                    )
                )

    def test_thresholds_are_selected_per_configuration(self):
        results = evaluate_cross_fitted_calibration(
            self.labels,
            self.probabilities,
            self.classes,
            self.groups,
        )

        expected_groups = set(np.unique(self.groups))

        for result in results.values():
            with self.subTest(method=result.name):
                self.assertEqual(
                    set(result.thresholds),
                    expected_groups,
                )

    def test_coverage_is_between_zero_and_one(self):
        results = evaluate_cross_fitted_calibration(
            self.labels,
            self.probabilities,
            self.classes,
            self.groups,
        )

        for result in results.values():
            with self.subTest(method=result.name):
                self.assertGreaterEqual(result.coverage, 0.0)
                self.assertLessEqual(result.coverage, 1.0)
                self.assertEqual(
                    result.accepted_count,
                    int(result.accepted.sum()),
                )

    def test_metrics_are_finite(self):
        results = evaluate_cross_fitted_calibration(
            self.labels,
            self.probabilities,
            self.classes,
            self.groups,
        )

        for result in results.values():
            with self.subTest(method=result.name):
                self.assertTrue(np.isfinite(result.ece))
                self.assertTrue(np.isfinite(result.brier_score))
                self.assertGreaterEqual(result.ece, 0.0)
                self.assertGreaterEqual(result.brier_score, 0.0)

    def test_raw_probabilities_are_unchanged(self):
        results = evaluate_cross_fitted_calibration(
            self.labels,
            self.probabilities,
            self.classes,
            self.groups,
        )

        np.testing.assert_array_equal(
            results["raw"].probabilities,
            self.probabilities,
        )

    def test_invalid_probability_shape_is_rejected(self):
        with self.assertRaises(ValueError):
            evaluate_cross_fitted_calibration(
                self.labels,
                self.probabilities[:, :2],
                self.classes,
                self.groups,
            )

    def test_probability_rows_must_sum_to_one(self):
        invalid = self.probabilities.copy()
        invalid[0] *= 0.5

        with self.assertRaises(ValueError):
            evaluate_cross_fitted_calibration(
                self.labels,
                invalid,
                self.classes,
                self.groups,
            )

    def test_negative_probabilities_are_rejected(self):
        invalid = self.probabilities.copy()
        invalid[0, 0] = -0.1

        with self.assertRaises(ValueError):
            evaluate_cross_fitted_calibration(
                self.labels,
                invalid,
                self.classes,
                self.groups,
            )

    def test_non_finite_probabilities_are_rejected(self):
        invalid = self.probabilities.copy()
        invalid[0, 0] = np.nan

        with self.assertRaises(ValueError):
            evaluate_cross_fitted_calibration(
                self.labels,
                invalid,
                self.classes,
                self.groups,
            )

    def test_mismatched_group_count_is_rejected(self):
        with self.assertRaises(ValueError):
            evaluate_cross_fitted_calibration(
                self.labels,
                self.probabilities,
                self.classes,
                self.groups[:-1],
            )

    def test_single_configuration_is_rejected(self):
        groups = np.full(len(self.labels), "only-config")

        with self.assertRaises(ValueError):
            evaluate_cross_fitted_calibration(
                self.labels,
                self.probabilities,
                self.classes,
                groups,
            )

    def test_missing_class_in_training_groups_is_rejected(self):
        mask = self.labels != "bulk"

        with self.assertRaises(ValueError):
            evaluate_cross_fitted_calibration(
                self.labels[mask],
                self.probabilities[mask],
                self.classes,
                self.groups[mask],
            )

    def test_invalid_target_precision_is_rejected(self):
        for target in (0.0, 1.1, -0.1, True):
            with self.subTest(target=target):
                with self.assertRaises(ValueError):
                    evaluate_cross_fitted_calibration(
                        self.labels,
                        self.probabilities,
                        self.classes,
                        self.groups,
                        target_precision=target,
                    )


if __name__ == "__main__":
    unittest.main()
