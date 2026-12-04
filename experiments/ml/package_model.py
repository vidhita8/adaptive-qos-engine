"""Package an exploratory v1 model using development configurations only."""

import argparse
import hashlib
import json
from pathlib import Path
from time import perf_counter

import joblib
import numpy as np
import sklearn
from sklearn.model_selection import GridSearchCV, LeaveOneGroupOut
from threadpoolctl import threadpool_limits

from experiments.ml.calibration import (
    CALIBRATION_METHODS,
    DEFAULT_TARGET_PRECISION,
    _apply_isotonic_calibrator,
    _apply_sigmoid_calibrator,
    _fit_isotonic_calibrator,
    _fit_sigmoid_calibrator,
    _select_precision_threshold,
)
from experiments.ml.data import DEFAULT_CSV, load_exploratory_data
from experiments.ml.evaluation import SCORING, run_nested_loco_evaluation
from experiments.ml.models import DEFAULT_RANDOM_STATE, build_model, get_parameter_grid


def predict_probabilities(bundle, features):
    probabilities = bundle["model"].predict_proba(features)
    if bundle["method"] == "sigmoid":
        return _apply_sigmoid_calibrator(bundle["calibrator"], probabilities)
    if bundle["method"] == "isotonic":
        return _apply_isotonic_calibrator(bundle["calibrator"], probabilities)
    return probabilities


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("output", type=Path)
    parser.add_argument("--method", choices=CALIBRATION_METHODS, required=True)
    args = parser.parse_args()
    args.output.mkdir(parents=True, exist_ok=False)
    data = load_exploratory_data()
    features = data.without_protocol()
    name = "hist_gradient_boosting"
    with threadpool_limits(limits=1):
        oof = run_nested_loco_evaluation(
            features, data.y, data.groups, name, include_protocol=False
        )
        search = GridSearchCV(
            build_model(name), get_parameter_grid(name), scoring=SCORING,
            cv=LeaveOneGroupOut(), error_score="raise", n_jobs=1,
        ).fit(features, data.y, groups=data.groups)
        classes = oof.class_labels
        if not np.array_equal(search.classes_, classes):
            raise RuntimeError("Training and evaluation class orders differ")

        probabilities = oof.probabilities
        calibrator = None
        if args.method == "sigmoid":
            calibrator = _fit_sigmoid_calibrator(probabilities, data.y, classes)
            probabilities = _apply_sigmoid_calibrator(calibrator, probabilities)
        elif args.method == "isotonic":
            calibrator = _fit_isotonic_calibrator(probabilities, data.y, classes)
            probabilities = _apply_isotonic_calibrator(calibrator, probabilities)

        threshold = _select_precision_threshold(
            data.y, probabilities, classes, DEFAULT_TARGET_PRECISION
        )
        bundle = {
            "model": search.best_estimator_, "method": args.method,
            "calibrator": calibrator, "threshold": threshold,
            "features": data.feature_names[1:], "classes": classes,
        }
        filename = args.output / "v1-model.joblib"
        joblib.dump(bundle, filename, compress=3)
        restored = joblib.load(filename)
        np.testing.assert_allclose(
            predict_probabilities(restored, features[:16]),
            predict_probabilities(bundle, features[:16]),
        )
        latencies = []
        for row in features[:200]:
            start = perf_counter()
            predict_probabilities(restored, row[None, :])
            latencies.append((perf_counter() - start) * 1000)
        start = perf_counter()
        predict_probabilities(restored, features)
        throughput = len(features) / (perf_counter() - start)

    configurations = np.unique(data.groups).tolist()
    card = {
        "evaluation": "Exploratory v1 grouped validation",
        "model": name,
        "features": list(bundle["features"]),
        "training_configurations": configurations,
        "allocation_sha256": hashlib.sha256(json.dumps(configurations).encode()).hexdigest(),
        "dataset_sha256": hashlib.sha256(DEFAULT_CSV.read_bytes()).hexdigest(),
        "random_seed": DEFAULT_RANDOM_STATE,
        "scikit_learn": sklearn.__version__,
        "numpy": np.__version__,
        "best_parameters": search.best_params_,
        "exploratory_accuracy": oof.accuracy,
        "exploratory_macro_f1": oof.macro_f1,
        "calibration_method": args.method,
        "confidence_threshold": threshold,
        "target_precision": DEFAULT_TARGET_PRECISION,
        "abstention_rule": "Abstain if the threshold is absent or confidence is below it",
        "limitations": "Full-flow features; no independent confirmation or early-flow metrics",
        "model_size_bytes": filename.stat().st_size,
        "single_flow_latency_ms_p50": float(np.median(latencies)),
        "single_flow_latency_ms_p95": float(np.quantile(latencies, .95)),
        "batch_flows_per_second": throughput,
    }
    (args.output / "model-card.json").write_text(json.dumps(card, indent=2) + "\n")


if __name__ == "__main__":
    main()
