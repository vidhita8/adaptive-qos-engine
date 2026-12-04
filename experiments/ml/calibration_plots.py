"""Generate held-out reliability and precision–coverage plots for v1."""

import argparse
from pathlib import Path

import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
import numpy as np

from experiments.ml.calibration import DEFAULT_ECE_BINS, DEFAULT_TARGET_PRECISION
from experiments.ml.data import load_exploratory_data
from experiments.ml.nested_calibration import evaluate_nested_calibration


def plot_calibration(labels, results, output_dir):
    classes = np.unique(labels)
    reliability, reliability_axis = plt.subplots()
    coverage, coverage_axis = plt.subplots()
    bins = np.linspace(0, 1, DEFAULT_ECE_BINS + 1)
    reliability_axis.plot([0, 1], [0, 1], color="gray", linestyle="--")
    coverage_axis.axhline(DEFAULT_TARGET_PRECISION, color="gray", linestyle="--")
    for method, result in results.items():
        confidence = result.probabilities.max(axis=1)
        correct = classes[result.probabilities.argmax(axis=1)] == labels
        bin_indices = np.minimum(
            np.searchsorted(bins, confidence, side="right") - 1,
            DEFAULT_ECE_BINS - 1,
        )
        bin_counts = np.bincount(bin_indices, minlength=DEFAULT_ECE_BINS)
        nonempty = bin_counts > 0
        mean_confidence = np.bincount(
            bin_indices, weights=confidence, minlength=DEFAULT_ECE_BINS
        )[nonempty] / bin_counts[nonempty]
        accuracy = np.bincount(
            bin_indices, weights=correct, minlength=DEFAULT_ECE_BINS
        )[nonempty] / bin_counts[nonempty]
        reliability_axis.plot(mean_confidence, accuracy, marker="o", label=method)

        ordered = np.argsort(-confidence)
        sorted_confidence = confidence[ordered]
        endpoints = np.r_[np.flatnonzero(np.diff(sorted_confidence)), len(labels) - 1]
        accepted = endpoints + 1
        precision = np.cumsum(correct[ordered])[endpoints] / accepted
        (line,) = coverage_axis.plot(accepted / len(labels), precision, label=method)
        if result.accepted_precision is not None:
            coverage_axis.scatter(result.coverage, result.accepted_precision,
                                  color=line.get_color(), zorder=3)

    reliability_axis.set(xlabel="Mean top-label confidence", ylabel="Accuracy",
                         title="v1 held-out reliability")
    coverage_axis.set(xlabel="Fraction of flows accepted", ylabel="Accepted precision",
                      title="v1 confidence sweep and fold-selected operating points")
    coverage_axis.set_xlim(0, 1)
    coverage_axis.set_ylim(0, 1.01)
    for figure, axis, filename in (
        (reliability, reliability_axis, "reliability.png"),
        (coverage, coverage_axis, "precision-coverage.png"),
    ):
        axis.legend()
        figure.savefig(output_dir / filename, dpi=180, bbox_inches="tight")
        plt.close(figure)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("output_dir", type=Path)
    parser.add_argument("--checkpoint-dir", type=Path, required=True)
    args = parser.parse_args()
    args.output_dir.mkdir(parents=True, exist_ok=True)
    args.checkpoint_dir.mkdir(parents=True, exist_ok=True)
    data = load_exploratory_data()
    results = evaluate_nested_calibration(data, args.checkpoint_dir)
    plot_calibration(data.y, results, args.output_dir)


if __name__ == "__main__":
    main()
