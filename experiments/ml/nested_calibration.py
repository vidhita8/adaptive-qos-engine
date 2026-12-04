"""Evaluate calibration with nested configuration-level isolation."""

from __future__ import annotations

import argparse
import json
import hashlib
from types import SimpleNamespace
from pathlib import Path

import numpy as np
from threadpoolctl import threadpool_limits

from experiments.ml.calibration import evaluate_cross_fitted_calibration
from experiments.ml.data import load_exploratory_data
from experiments.ml.evaluation import run_nested_loco_evaluation


def evaluate_nested_calibration(dataset, checkpoint_dir=None):
    """Fit each calibrator using OOF predictions built inside its outer fold."""
    features = dataset.without_protocol()
    labels = dataset.y
    groups = dataset.groups

    def evaluate(X, y, configurations):
        if checkpoint_dir is not None:
            digest = hashlib.sha256()
            for array in (X, y, configurations):
                digest.update(repr((array.shape, array.dtype.str)).encode())
                digest.update(array.tobytes())
            for filename in ("evaluation.py", "models.py", "validation.py", "nested_calibration.py"):
                digest.update(Path(__file__).with_name(filename).read_bytes())
            checkpoint = checkpoint_dir / (digest.hexdigest() + ".npz")
            if checkpoint.exists():
                with np.load(checkpoint, allow_pickle=False) as saved:
                    return SimpleNamespace(
                        probabilities=saved["probabilities"],
                        class_labels=saved["class_labels"],
                    )

        result = run_nested_loco_evaluation(
            X, y, configurations, "hist_gradient_boosting",
            include_protocol=False,
        )

        if checkpoint_dir is not None:
            temporary = checkpoint.with_suffix(".partial")
            with temporary.open("wb") as output:
                np.savez_compressed(
                    output, probabilities=result.probabilities,
                    class_labels=result.class_labels,
                )
            temporary.replace(checkpoint)
        return result

    with threadpool_limits(limits=1):
        outer = evaluate(features, labels, groups)

        def training_probabilities(held_out):
            print(f"Generating calibration training predictions for {held_out}", flush=True)
            training = groups != held_out
            inner = evaluate(features[training], labels[training], groups[training])
            if not (inner.class_labels == outer.class_labels).all():
                raise RuntimeError("Calibration probability class order differs")
            return inner.probabilities

        return evaluate_cross_fitted_calibration(
            labels, outer.probabilities, outer.class_labels, groups,
            training_probabilities=training_probabilities,
        )


def summarize_calibration(dataset, results):
    """Report pooled metrics and exploratory configuration-bootstrap intervals."""
    classes = np.unique(dataset.y)
    configurations, group_indices = np.unique(dataset.groups, return_inverse=True)
    # Resample whole configurations. Use the same draws for each method.
    rng = np.random.default_rng(42)
    draws = rng.integers(len(configurations), size=(10_000, len(configurations)))
    report = {}
    for name, result in results.items():
        correct = classes[result.probabilities.argmax(axis=1)] == dataset.y
        accepted = np.bincount(group_indices[result.accepted], minlength=len(configurations))
        accepted_correct = np.bincount(
            group_indices[result.accepted & correct], minlength=len(configurations)
        )
        sampled_accepted = accepted[draws].sum(axis=1)
        usable = sampled_accepted > 0
        interval = None
        if np.count_nonzero(accepted) >= 2:
            sampled_correct = accepted_correct[draws].sum(axis=1)
            interval = np.quantile(
                sampled_correct[usable] / sampled_accepted[usable], [0.025, 0.975]
            ).tolist()
        report[name] = {
            "ece": result.ece,
            "brier_score": result.brier_score,
            "total_flows": len(dataset.y),
            "coverage": result.coverage,
            "accepted_precision": result.accepted_precision,
            "accepted_count": result.accepted_count,
            "accepted_correct_count": int(accepted_correct.sum()),
            "accepted_precision_ci95": interval,
            "accepted_precision_ci_method": (
                "Exploratory percentile bootstrap of held-out configurations; "
                "fixed predictions, no refitting; conditional on nonzero acceptance"
            ),
            "bootstrap_draws_with_acceptance": int(usable.sum()),
            "thresholds": result.thresholds,
            "configurations": {
                str(group): {
                    "accepted_count": int(accepted[index]),
                    "accepted_correct_count": int(accepted_correct[index]),
                }
                for index, group in enumerate(configurations)
            },
        }
    return report


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("output", type=Path, help="Path for a new JSON report")
    parser.add_argument("--checkpoint-dir", type=Path)
    args = parser.parse_args()
    if args.output.exists():
        parser.error(f"Output already exists: {args.output}")
    dataset = load_exploratory_data()
    if args.checkpoint_dir is not None:
        args.checkpoint_dir.mkdir(parents=True, exist_ok=True)
    results = evaluate_nested_calibration(dataset, args.checkpoint_dir)
    report = summarize_calibration(dataset, results)
    with args.output.open("x") as output:
        json.dump(report, output, indent=2)
        output.write("\n")


if __name__ == "__main__":
    main()
