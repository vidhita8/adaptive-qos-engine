"""Score the frozen v1 model and baselines on reserved fresh captures."""

import argparse
import hashlib
import json
from datetime import datetime, timezone
from pathlib import Path

import joblib
import numpy as np
from threadpoolctl import threadpool_limits

from experiments.ml.baselines import MajorityClassifier, TrafficRuleClassifier
from experiments.ml.data import load_exploratory_data
from experiments.ml.package_model import predict_probabilities
from experiments.ml.v1_report import summarize


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("dataset", type=Path)
    parser.add_argument("split", type=Path)
    parser.add_argument("bundle", type=Path)
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    split_bytes = args.split.read_bytes()
    split = json.loads(split_bytes)
    groups = split["confirmation"]
    training = load_exploratory_data()
    if len(groups) < 2 or len(set(groups)) != len(groups):
        raise ValueError("Confirmation requires distinct configurations")
    if set(groups) & (set(training.groups) | set(split["development"])):
        raise ValueError("Confirmation overlaps development")

    bundle = joblib.load(args.bundle)
    if tuple(bundle["features"]) != training.feature_names[1:]:
        raise ValueError("Model feature order does not match the dataset")
    X_train = training.without_protocol()
    majority = MajorityClassifier().fit(X_train, training.y)
    rules = TrafficRuleClassifier().fit(X_train, training.y)
    audit = {
        "access_utc": datetime.now(timezone.utc).isoformat(),
        "split_sha256": hashlib.sha256(split_bytes).hexdigest(),
        "bundle_sha256": hashlib.sha256(args.bundle.read_bytes()).hexdigest(),
    }
    with args.output.with_suffix(".access.json").open("x") as handle:
        json.dump(audit, handle, indent=2)
    captures = [load_exploratory_data(args.dataset / group / "flows.csv") for group in groups]
    for group, capture in zip(groups, captures, strict=True):
        if set(capture.groups) != {group}:
            raise ValueError(f"Capture configuration does not match {group}")
    y = np.concatenate([capture.y for capture in captures])
    configurations = np.concatenate([capture.groups for capture in captures])
    X = np.concatenate([capture.without_protocol() for capture in captures])
    classes = bundle["classes"]
    if not np.array_equal(np.unique(y), classes):
        raise ValueError("Confirmation captures do not contain all model classes")
    with threadpool_limits(limits=1):
        probabilities = predict_probabilities(bundle, X)
    prediction = classes[probabilities.argmax(axis=1)]
    threshold = bundle["threshold"]
    accepted = probabilities.max(axis=1) >= threshold if threshold is not None else np.zeros(len(y), bool)
    correct = prediction == y
    rng = np.random.default_rng(42)
    draws = rng.integers(len(groups), size=(10000, len(groups)))
    ordered = np.unique(configurations)
    counts = np.asarray([(accepted & (configurations == group)).sum() for group in ordered])
    successes = np.asarray([(accepted & correct & (configurations == group)).sum() for group in ordered])
    sampled_counts = counts[draws].sum(axis=1)
    usable = sampled_counts > 0
    interval = None
    if np.count_nonzero(counts) > 1:
        interval = np.quantile(
            successes[draws].sum(axis=1)[usable] / sampled_counts[usable], [.025, .975]
        ).tolist()
    report = {
        **audit,
        "configuration_count": len(groups),
        "flows": len(y),
        "threshold": threshold,
        "accepted_count": int(accepted.sum()),
        "accepted_correct": int((correct & accepted).sum()),
        "coverage": float(accepted.mean()),
        "accepted_precision": float(correct[accepted].mean()) if accepted.any() else None,
        "accepted_precision_ci95_configuration_bootstrap": interval,
        "methods": {
            name: summarize(y, labels, configurations, classes, draws)
            for name, labels in (
                ("majority", majority.predict(X)),
                ("traffic_rules", rules.predict(X)),
                ("frozen_v1_model", prediction),
            )
        },
    }
    with args.output.open("x") as handle:
        json.dump(report, handle, indent=2)
        handle.write("\n")


if __name__ == "__main__":
    main()
