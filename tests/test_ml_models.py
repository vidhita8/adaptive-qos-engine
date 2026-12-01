
import unittest

from sklearn.ensemble import (
    HistGradientBoostingClassifier,
    RandomForestClassifier,
)
from sklearn.pipeline import Pipeline

from experiments.ml.models import (
    DEFAULT_RANDOM_STATE,
    MODEL_NAMES,
    build_model,
    get_parameter_grid,
)


class TestBuildModel(unittest.TestCase):
    def test_random_forest_returns_pipeline(self):
        model = build_model("random_forest")

        self.assertIsInstance(model, Pipeline)
        self.assertIsInstance(
            model.named_steps["classifier"],
            RandomForestClassifier,
        )

    def test_hist_gradient_boosting_returns_pipeline(self):
        model = build_model("hist_gradient_boosting")

        self.assertIsInstance(model, Pipeline)
        self.assertIsInstance(
            model.named_steps["classifier"],
            HistGradientBoostingClassifier,
        )

    def test_both_models_have_expected_pipeline_step(self):
        for model_name in MODEL_NAMES:
            with self.subTest(model=model_name):
                model = build_model(model_name)

                self.assertEqual(
                    list(model.named_steps),
                    ["classifier"],
                )

    def test_random_forest_uses_reproducible_settings(self):
        model = build_model("random_forest")
        classifier = model.named_steps["classifier"]

        self.assertEqual(classifier.n_estimators, 100)
        self.assertEqual(classifier.max_depth, 20)
        self.assertEqual(classifier.random_state, DEFAULT_RANDOM_STATE)
        self.assertEqual(classifier.n_jobs, 1)

    def test_hist_gradient_boosting_disables_internal_early_stopping(self):
        model = build_model("hist_gradient_boosting")
        classifier = model.named_steps["classifier"]

        self.assertFalse(classifier.early_stopping)
        self.assertEqual(classifier.random_state, DEFAULT_RANDOM_STATE)

    def test_custom_random_state_is_applied(self):
        for model_name in MODEL_NAMES:
            with self.subTest(model=model_name):
                model = build_model(model_name, random_state=123)
                classifier = model.named_steps["classifier"]

                self.assertEqual(classifier.random_state, 123)

    def test_rejects_unknown_model(self):
        with self.assertRaisesRegex(ValueError, "Unknown model"):
            build_model("unknown")  # type: ignore[arg-type]

    def test_rejects_boolean_random_state(self):
        with self.assertRaisesRegex(ValueError, "random_state"):
            build_model("random_forest", random_state=True)

    def test_rejects_non_integer_random_state(self):
        with self.assertRaisesRegex(ValueError, "random_state"):
            build_model("random_forest", random_state=4.2)  # type: ignore[arg-type]


class TestParameterGrids(unittest.TestCase):
    def test_random_forest_grid_contains_expected_parameters(self):
        grid = get_parameter_grid("random_forest")

        self.assertEqual(
            set(grid),
            {
                "classifier__max_features",
                "classifier__min_samples_leaf",
            },
        )

        self.assertEqual(grid["classifier__max_features"], ["sqrt", 0.7])
        self.assertEqual(grid["classifier__min_samples_leaf"], [2, 5])

    def test_hist_gradient_boosting_grid_contains_expected_parameters(self):
        grid = get_parameter_grid("hist_gradient_boosting")

        self.assertEqual(
            set(grid),
            {
                "classifier__learning_rate",
                "classifier__max_leaf_nodes",
            },
        )

        self.assertEqual(grid["classifier__learning_rate"], [0.05, 0.1])
        self.assertEqual(grid["classifier__max_leaf_nodes"], [15, 31])

    def test_random_forest_grid_has_four_combinations(self):
        grid = get_parameter_grid("random_forest")

        combinations = 1
        for values in grid.values():
            combinations *= len(values)

        self.assertEqual(combinations, 4)

    def test_hist_gradient_boosting_grid_has_four_combinations(self):
        grid = get_parameter_grid("hist_gradient_boosting")

        combinations = 1
        for values in grid.values():
            combinations *= len(values)

        self.assertEqual(combinations, 4)

    def test_rejects_unknown_model_grid(self):
        with self.assertRaisesRegex(ValueError, "Unknown model"):
            get_parameter_grid("unknown")  # type: ignore[arg-type]


if __name__ == "__main__":
    unittest.main()
