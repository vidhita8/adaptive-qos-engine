
"""Reproducible tree-based models for broadband traffic classification."""

from __future__ import annotations

from typing import Final, Literal

from sklearn.ensemble import (
    HistGradientBoostingClassifier,
    RandomForestClassifier,
)
from sklearn.pipeline import Pipeline


ModelName = Literal["random_forest", "hist_gradient_boosting"]

DEFAULT_RANDOM_STATE: Final[int] = 42

MODEL_NAMES: Final[tuple[str, ...]] = (
    "random_forest",
    "hist_gradient_boosting",
)


def build_model(
    model_name: ModelName,
    random_state: int = DEFAULT_RANDOM_STATE,
) -> Pipeline:
    """Build an unfitted model pipeline.

    The input feature matrix may contain either:
    - Eight features, including protocol.
    - Seven numeric features, excluding protocol.

    Feature selection must happen before calling fit or predict.
    """

    if not isinstance(random_state, int) or isinstance(random_state, bool):
        raise ValueError("random_state must be an integer")

    if model_name == "random_forest":
        classifier = RandomForestClassifier(
            n_estimators=100,
            max_depth=20,
            random_state=random_state,
            n_jobs=1,
        )

    elif model_name == "hist_gradient_boosting":
        classifier = HistGradientBoostingClassifier(
            random_state=random_state,
            early_stopping=False,
        )

    else:
        raise ValueError(
            f"Unknown model {model_name!r}. "
            f"Expected one of: {MODEL_NAMES}"
        )

    return Pipeline(
        steps=[
            ("classifier", classifier),
        ]
    )


def get_parameter_grid(model_name: ModelName) -> dict[str, list]:
    """Return a compact hyperparameter grid for grouped model selection.

    The caller must perform tuning using training configurations only.
    Both grids intentionally contain four combinations to keep nested
    configuration-grouped validation computationally practical.
    """

    if model_name == "random_forest":
        return {
            "classifier__max_features": ["sqrt", 0.7],
            "classifier__min_samples_leaf": [2, 5],
        }

    if model_name == "hist_gradient_boosting":
        return {
            "classifier__learning_rate": [0.05, 0.1],
            "classifier__max_leaf_nodes": [15, 31],
        }

    raise ValueError(
        f"Unknown model {model_name!r}. "
        f"Expected one of: {MODEL_NAMES}"
    )
