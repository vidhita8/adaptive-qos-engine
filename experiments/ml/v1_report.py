"""Summarize saved exploratory v1 predictions and reproducible LOCO baselines."""

import argparse
import hashlib
import json
from pathlib import Path

import numpy as np
from sklearn.metrics import classification_report, confusion_matrix, f1_score

from experiments.ml.data import DEFAULT_CSV, load_exploratory_data
from experiments.ml.validation import run_loco_baselines


DEFAULT_OOF = Path("experiments/ml/hgb_loco_oof_v1.npz")


def summarize(y, predictions, groups, classes, draws):
    masks = [groups == group for group in np.unique(groups)]
    counts = np.stack([
        confusion_matrix(y[mask], predictions[mask], labels=classes)
        for mask in masks
    ])
    sampled = counts[draws].sum(axis=1)
    denominator = sampled.sum(axis=1) + sampled.sum(axis=2)
    numerator = 2 * np.diagonal(sampled, axis1=1, axis2=2)
    f1 = np.divide(numerator, denominator, out=np.zeros_like(numerator, dtype=float),
                   where=denominator > 0).mean(axis=1)
    return {
        "accuracy": float(np.mean(y == predictions)),
        "macro_f1": f1_score(y, predictions, labels=classes, average="macro", zero_division=0),
        "macro_f1_ci95_configuration_bootstrap": np.quantile(f1, [.025, .975]).tolist(),
        "class_order": classes.tolist(),
        "confusion_matrix": counts.sum(axis=0).tolist(),
        "class_metrics": classification_report(
            y, predictions, labels=classes, output_dict=True, zero_division=0,
        ),
        "per_configuration": {
            str(group): {
                "flows": int(mask.sum()),
                "accuracy": float(np.mean(y[mask] == predictions[mask])),
                "macro_f1": f1_score(
                    y[mask], predictions[mask], labels=classes, average="macro", zero_division=0,
                ),
            }
            for group, mask in zip(np.unique(groups), masks, strict=True)
        },
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    dataset = load_exploratory_data()
    with np.load(DEFAULT_OOF, allow_pickle=False) as saved:
        np.testing.assert_array_equal(saved["flow_indices"], np.arange(dataset.row_count))
        np.testing.assert_array_equal(saved["true_labels"], dataset.y)
        np.testing.assert_array_equal(saved["validation_configs"], dataset.groups)
        np.testing.assert_array_equal(saved["class_labels"], np.unique(dataset.y))
        np.testing.assert_array_equal(
            saved["class_labels"][saved["probabilities"].argmax(axis=1)], saved["predictions"]
        )
        predictions = saved["predictions"]
    baselines = run_loco_baselines(dataset.without_protocol(), dataset.y, dataset.groups)
    rng = np.random.default_rng(42)
    draws = rng.integers(dataset.config_count, size=(10000, dataset.config_count))
    report = {
        "evaluation": "Exploratory v1 LOCO; fixed predictions, no refitting in bootstrap",
        "dataset_sha256": hashlib.sha256(DEFAULT_CSV.read_bytes()).hexdigest(),
        "oof_sha256": hashlib.sha256(DEFAULT_OOF.read_bytes()).hexdigest(),
        "flows": dataset.row_count,
        "configurations": dataset.config_count,
        "methods": {
            name: summarize(dataset.y, labels, dataset.groups, np.unique(dataset.y), draws)
            for name, labels in (
                ("majority", baselines.majority_predictions),
                ("traffic_rules", baselines.rule_predictions),
                ("hist_gradient_boosting_without_protocol", predictions),
            )
        },
    }
    args.output.write_text(json.dumps(report, indent=2) + "\n")


if __name__ == "__main__":
    main()
