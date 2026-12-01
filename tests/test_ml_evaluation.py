
import unittest

import numpy as np

from experiments.ml.evaluation import (
    run_nested_loco_evaluation,
)


EXPECTED_CLASSES = np.asarray(
    ["bulk", "gaming", "interactive", "streaming"],
    dtype=str,
)


class TestNestedLOCOEvaluation(unittest.TestCase):
    @staticmethod
    def make_data(include_protocol: bool = False):
        rng = np.random.default_rng(42)

        class_features = {
            "interactive": np.array(
                [120.0, 60.0, 0.012, 0.013, 10000.0, 85.0, 0.50]
            ),
            "gaming": np.array(
                [110.0, 55.0, 0.008, 0.018, 14000.0, 130.0, 0.50]
            ),
            "streaming": np.array(
                [775.0, 710.0, 0.001, 0.007, 780000.0, 1000.0, 0.48]
            ),
            "bulk": np.array(
                [815.0, 710.0, 0.002, 0.011, 490000.0, 620.0, 0.47]
            ),
        }

        X_rows = []
        y_rows = []
        group_rows = []

        for config_index in range(4):
            config_id = f"cfg-{config_index + 1:02d}"

            for label, center in class_features.items():
                for _ in range(3):
                    noise = rng.normal(0.0, 0.01, size=7)
                    features = center * (1.0 + noise)

                    if include_protocol:
                        protocol = (
                            1.0
                            if label in ("interactive", "gaming")
                            else 0.0
                        )
                        features = np.concatenate(
                            ([protocol], features)
                        )

                    X_rows.append(features)
                    y_rows.append(label)
                    group_rows.append(config_id)

        return (
            np.asarray(X_rows, dtype=np.float64),
            np.asarray(y_rows, dtype=str),
            np.asarray(group_rows, dtype=str),
        )

    def test_generates_prediction_for_every_row(self):
        X, y, groups = self.make_data()

        result = run_nested_loco_evaluation(
            X,
            y,
            groups,
            "random_forest",
            include_protocol=False,
        )

        self.assertEqual(len(result.predictions), len(y))
        self.assertEqual(len(result.true_labels), len(y))
        self.assertEqual(len(result.flow_indices), len(y))
        self.assertTrue(np.all(result.flow_indices == np.arange(len(y))))

    def test_generates_one_outer_result_per_configuration(self):
        X, y, groups = self.make_data()

        result = run_nested_loco_evaluation(
            X,
            y,
            groups,
            "random_forest",
            include_protocol=False,
        )

        self.assertEqual(len(result.fold_macro_f1), 4)
        self.assertEqual(len(result.best_params), 4)
        self.assertEqual(
            set(result.fold_macro_f1),
            set(groups.tolist()),
        )

    def test_each_row_is_evaluated_in_its_own_configuration_fold(self):
        X, y, groups = self.make_data()

        result = run_nested_loco_evaluation(
            X,
            y,
            groups,
            "random_forest",
            include_protocol=False,
        )

        np.testing.assert_array_equal(
            result.validation_configs,
            groups,
        )

    def test_predictions_are_valid_traffic_labels(self):
        X, y, groups = self.make_data()

        result = run_nested_loco_evaluation(
            X,
            y,
            groups,
            "random_forest",
            include_protocol=False,
        )

        allowed = {"interactive", "gaming", "streaming", "bulk"}

        self.assertTrue(set(result.predictions.tolist()).issubset(allowed))

    def test_result_records_model_and_protocol_setting(self):
        X, y, groups = self.make_data(include_protocol=True)

        result = run_nested_loco_evaluation(
            X,
            y,
            groups,
            "random_forest",
            include_protocol=True,
        )

        self.assertEqual(result.model_name, "random_forest")
        self.assertTrue(result.includes_protocol)

    def test_supports_protocol_free_features(self):
        X, y, groups = self.make_data(include_protocol=False)

        result = run_nested_loco_evaluation(
            X,
            y,
            groups,
            "random_forest",
            include_protocol=False,
        )

        self.assertFalse(result.includes_protocol)
        self.assertEqual(result.model_name, "random_forest")

    def test_supports_protocol_included_features(self):
        X, y, groups = self.make_data(include_protocol=True)

        result = run_nested_loco_evaluation(
            X,
            y,
            groups,
            "random_forest",
            include_protocol=True,
        )

        self.assertTrue(result.includes_protocol)

    def test_returns_stable_class_order(self):
        X, y, groups = self.make_data()

        result = run_nested_loco_evaluation(
            X,
            y,
            groups,
            "random_forest",
            include_protocol=False,
        )

        np.testing.assert_array_equal(
            result.class_labels,
            EXPECTED_CLASSES,
        )

    def test_generates_probability_for_every_row_and_class(self):
        X, y, groups = self.make_data()

        result = run_nested_loco_evaluation(
            X,
            y,
            groups,
            "random_forest",
            include_protocol=False,
        )

        self.assertEqual(
            result.probabilities.shape,
            (len(y), len(EXPECTED_CLASSES)),
        )

        self.assertTrue(np.isfinite(result.probabilities).all())

    def test_probabilities_are_between_zero_and_one(self):
        X, y, groups = self.make_data()

        result = run_nested_loco_evaluation(
            X,
            y,
            groups,
            "random_forest",
            include_protocol=False,
        )

        self.assertTrue(np.all(result.probabilities >= 0.0))
        self.assertTrue(np.all(result.probabilities <= 1.0))

    def test_probability_rows_sum_to_one(self):
        X, y, groups = self.make_data()

        result = run_nested_loco_evaluation(
            X,
            y,
            groups,
            "random_forest",
            include_protocol=False,
        )

        np.testing.assert_allclose(
            result.probabilities.sum(axis=1),
            np.ones(len(y)),
            rtol=1e-6,
            atol=1e-8,
        )

    def test_probability_argmax_matches_hard_predictions(self):
        X, y, groups = self.make_data()

        result = run_nested_loco_evaluation(
            X,
            y,
            groups,
            "random_forest",
            include_protocol=False,
        )

        probability_predictions = result.class_labels[
            np.argmax(result.probabilities, axis=1)
        ]

        np.testing.assert_array_equal(
            probability_predictions,
            result.predictions,
        )

    def test_probability_generation_supports_protocol(self):
        X, y, groups = self.make_data(include_protocol=True)

        result = run_nested_loco_evaluation(
            X,
            y,
            groups,
            "random_forest",
            include_protocol=True,
        )

        self.assertEqual(
            result.probabilities.shape,
            (len(y), len(EXPECTED_CLASSES)),
        )

        self.assertTrue(np.isfinite(result.probabilities).all())

        np.testing.assert_allclose(
            result.probabilities.sum(axis=1),
            np.ones(len(y)),
            rtol=1e-6,
            atol=1e-8,
        )

    def test_computes_pooled_metrics(self):
        X, y, groups = self.make_data()

        result = run_nested_loco_evaluation(
            X,
            y,
            groups,
            "random_forest",
            include_protocol=False,
        )

        self.assertGreaterEqual(result.accuracy, 0.0)
        self.assertLessEqual(result.accuracy, 1.0)
        self.assertGreaterEqual(result.macro_f1, 0.0)
        self.assertLessEqual(result.macro_f1, 1.0)

    def test_rejects_wrong_feature_count_without_protocol(self):
        X, y, groups = self.make_data(include_protocol=True)

        with self.assertRaisesRegex(ValueError, "Expected 7 features"):
            run_nested_loco_evaluation(
                X,
                y,
                groups,
                "random_forest",
                include_protocol=False,
            )

    def test_rejects_wrong_feature_count_with_protocol(self):
        X, y, groups = self.make_data(include_protocol=False)

        with self.assertRaisesRegex(ValueError, "Expected 8 features"):
            run_nested_loco_evaluation(
                X,
                y,
                groups,
                "random_forest",
                include_protocol=True,
            )

    def test_rejects_mismatched_input_lengths(self):
        X, y, groups = self.make_data()

        with self.assertRaisesRegex(ValueError, "same number of rows"):
            run_nested_loco_evaluation(
                X,
                y[:-1],
                groups,
                "random_forest",
                include_protocol=False,
            )

    def test_rejects_non_finite_features(self):
        X, y, groups = self.make_data()
        X[0, 0] = np.nan

        with self.assertRaisesRegex(ValueError, "non-finite"):
            run_nested_loco_evaluation(
                X,
                y,
                groups,
                "random_forest",
                include_protocol=False,
            )

    def test_rejects_unknown_model(self):
        X, y, groups = self.make_data()

        with self.assertRaisesRegex(ValueError, "Unknown model"):
            run_nested_loco_evaluation(
                X,
                y,
                groups,
                "unknown",  # type: ignore[arg-type]
                include_protocol=False,
            )

    def test_rejects_invalid_random_state(self):
        X, y, groups = self.make_data()

        with self.assertRaisesRegex(ValueError, "random_state"):
            run_nested_loco_evaluation(
                X,
                y,
                groups,
                "random_forest",
                include_protocol=False,
                random_state=True,
            )


if __name__ == "__main__":
    unittest.main()
