"""Train age-specific models and score reserved packet-capture configurations."""

import argparse
import csv
import hashlib
import json
from datetime import datetime, timezone
from pathlib import Path

import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
import numpy as np
from sklearn.metrics import accuracy_score, classification_report, f1_score
from sklearn.model_selection import GridSearchCV, LeaveOneGroupOut
from threadpoolctl import threadpool_limits

from experiments.datasets.early_features import (
    DEFAULT_AGES_S,
    MODEL_FEATURE_FIELDS,
    extract_early_features,
)
from experiments.ml.data import TRAFFIC_LABELS
from experiments.ml.models import build_model, get_parameter_grid


FEATURES = tuple(field for field in MODEL_FEATURE_FIELDS if field not in {"protocol", "age_s"})
MODEL = "hist_gradient_boosting"
EXPECTED_LABELS = sorted(TRAFFIC_LABELS)


def extract_groups(dataset, groups, output):
    rows = []
    counts = {}
    for group in groups:
        capture = dataset / group
        features = output / f"{group}.csv"
        summary = extract_early_features(
            capture / "flows.csv", capture / "packet_events.csv", features
        )
        counts[group] = summary["input_flows"]
        with features.open() as source:
            for row in csv.DictReader(source):
                if row["generator_config_id"] != group:
                    raise ValueError(f"Unexpected configuration in {features}")
                rows.append(row)
    return rows, counts


def arrays(rows, age):
    selected = [row for row in rows if float(row["age_s"]) == age]
    features = np.asarray([[float(row[key]) for key in FEATURES] for row in selected])
    labels = np.asarray([row["label"] for row in selected])
    groups = np.asarray([row["generator_config_id"] for row in selected])
    if sorted(set(labels)) != EXPECTED_LABELS:
        raise ValueError(f"Missing or unexpected workload class at age {age}")
    return features, labels, groups


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("dataset", type=Path)
    parser.add_argument("split", type=Path)
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    split_bytes = args.split.read_bytes()
    split = json.loads(split_bytes)
    development = split["development"]
    confirmation = split["confirmation"]
    if len(set(development + confirmation)) != len(development) + len(confirmation):
        raise ValueError("Configuration allocations must be unique and disjoint")
    if min(len(development), len(confirmation)) < 2:
        raise ValueError("Each allocation needs multiple configurations")
    args.output.mkdir(parents=True, exist_ok=False)
    train, _ = extract_groups(args.dataset, development, args.output)
    models = {}
    with threadpool_limits(limits=1):
        for age in DEFAULT_AGES_S:
            X, y, groups = arrays(train, age)
            model = GridSearchCV(
                build_model(MODEL), get_parameter_grid(MODEL), scoring="f1_macro",
                cv=LeaveOneGroupOut(), n_jobs=1, error_score="raise",
            )
            models[age] = model.fit(X, y, groups=groups)
        split_hash = hashlib.sha256(split_bytes).hexdigest()
        audit = {
            "confirmation_access_utc": datetime.now(timezone.utc).isoformat(),
            "split_sha256": split_hash,
            "selected_parameters": {str(age): model.best_params_ for age, model in models.items()},
        }
        (args.output / "confirmation-access.json").write_text(json.dumps(audit, indent=2) + "\n")
        test, counts = extract_groups(args.dataset, confirmation, args.output)
        results = {}
        for age, model in models.items():
            X, y, groups = arrays(test, age)
            predictions = model.predict(X)
            results[str(age)] = {
                "accuracy": accuracy_score(y, predictions),
                "macro_f1": f1_score(y, predictions, average="macro", zero_division=0),
                "eligible_flows": len(y),
                "total_flows": sum(counts.values()),
                "coverage": len(y) / sum(counts.values()),
                "per_class": classification_report(
                    y, predictions, output_dict=True, zero_division=0
                ),
                "per_configuration": {
                    group: {
                        "flows": int(mask.sum()),
                        "coverage": float(mask.sum() / counts[group]),
                        "accuracy": float(np.mean(y[mask] == predictions[mask])),
                    }
                    for group in confirmation
                    if (mask := groups == group).any()
                },
            }
    report = {**audit, "features": FEATURES, "development": development,
              "confirmation": confirmation, "results": results}
    (args.output / "early-evaluation.json").write_text(json.dumps(report, indent=2) + "\n")

    fig, axis = plt.subplots()
    for metric, label in (("accuracy", "Accuracy"), ("coverage", "Coverage")):
        axis.plot(DEFAULT_AGES_S, [results[str(age)][metric] for age in DEFAULT_AGES_S],
                  marker="o", label=label)
    axis.set(xticks=DEFAULT_AGES_S, xlabel="Seconds since first observed packet",
             ylabel="Fraction", ylim=(0, 1.02), title="Early classification on reserved captures")
    axis.legend()
    fig.savefig(args.output / "early-evaluation.png", dpi=180, bbox_inches="tight")
    plt.close(fig)


if __name__ == "__main__":
    main()
