"""Render the Step 6 results from the completed experiment artifacts."""

import argparse
import json
from pathlib import Path


def percent(value):
    return "—" if value is None else f"{value:.2%}"


def interval(bounds):
    return "—" if bounds is None else "–".join(map(percent, bounds))


def render(root):
    def read(path):
        return json.loads((root / path).read_text())

    classification = read("classification.json")
    calibration = read("calibration.json")
    early = read("early/early-evaluation.json")
    confirmation = read("full-flow-confirmation.json")
    package = read("package/model-card.json")
    if early["split_sha256"] != confirmation["split_sha256"]:
        raise ValueError("Early and full-flow confirmation splits must match")

    lines = [
        "# Step 6 evaluation results", "",
        f"The exploratory v1 set contains {classification['flows']:,} flows in "
        f"{classification['configurations']} configurations. The model family was selected "
        "using these same configurations.", "",
        "| v1 method | Accuracy | Macro-F1 | 95% configuration bootstrap interval |",
        "| --- | ---: | ---: | ---: |",
    ]
    for name, metrics in classification["methods"].items():
        lines.append(f"| {name} | {percent(metrics['accuracy'])} | "
                     f"{percent(metrics['macro_f1'])} | "
                     f"{interval(metrics['macro_f1_ci95_configuration_bootstrap'])} |")
    lines.extend([
        "", "## v1 calibration", "",
        "| Method | Accepted flows | Coverage | Precision | 95% interval | ECE | Brier |",
        "| --- | ---: | ---: | ---: | ---: | ---: | ---: |",
    ])
    for name, metrics in calibration.items():
        lines.append(f"| {name} | {metrics['accepted_count']:,} | {percent(metrics['coverage'])} | "
                     f"{percent(metrics['accepted_precision'])} | "
                     f"{interval(metrics['accepted_precision_ci95'])} | {metrics['ece']:.4f} | "
                     f"{metrics['brier_score']:.4f} |")
    lines.extend([
        "", "Sigmoid was selected on v1. Its observed accepted precision was below the "
        "95% target. The intervals resample configurations while holding predictions fixed.",
        "", "## Fresh controlled confirmation", "",
        f"The full-flow package and age-specific models were evaluated on "
        f"{confirmation['configuration_count']} reserved configurations. "
        "The capture plan varies workload and network settings within the same testbed.",
        "", "| Full-flow method | Accuracy | Macro-F1 | 95% macro-F1 interval |",
        "| --- | ---: | ---: | ---: |",
    ])
    for name, metrics in confirmation["methods"].items():
        lines.append(f"| {name} | {percent(metrics['accuracy'])} | "
                     f"{percent(metrics['macro_f1'])} | "
                     f"{interval(metrics['macro_f1_ci95_configuration_bootstrap'])} |")
    lines.extend([
        "",
        f"The frozen threshold accepted {confirmation['accepted_count']:,} of "
        f"{confirmation['flows']:,} flows ({percent(confirmation['coverage'])} coverage). "
        f"Accepted precision was {percent(confirmation['accepted_precision'])} "
        f"(95% configuration bootstrap interval "
        f"{interval(confirmation['accepted_precision_ci95_configuration_bootstrap'])}). "
        "Four groups limit the precision of that interval.",
        "", "| Flow age | Eligible flows | Coverage | Accuracy | Macro-F1 |",
        "| --- | ---: | ---: | ---: | ---: |",
    ])
    for age, metrics in early["results"].items():
        lines.append(f"| {age} s | {metrics['eligible_flows']:,}/{metrics['total_flows']:,} | "
                     f"{percent(metrics['coverage'])} | {percent(metrics['accuracy'])} | "
                     f"{percent(metrics['macro_f1'])} |")
    lines.extend([
        "", "Early coverage counts flows with at least two packets observed by the specified "
        "age. Model inputs use packets at or before the observation cutoff.",
        "", "## Full-flow package", "",
        f"- Calibration method **{package['calibration_method']}**",
        f"- Confidence threshold **{package['confidence_threshold']}**",
        f"- Serialized size **{package['model_size_bytes']:,} bytes**",
        f"- Single-flow p50 and p95 **{package['single_flow_latency_ms_p50']:.3f} ms** and "
        f"**{package['single_flow_latency_ms_p95']:.3f} ms**",
        f"- Batch throughput **{package['batch_flows_per_second']:,.0f} flows/s**",
        "",
        "Timings use precomputed features on one VM thread. Packet capture and feature "
        "extraction are outside these measurements.",
        "",
        f"Packet split SHA-256 `{early['split_sha256']}`",
        "",
        "The JSON reports contain confusion matrices, per-class metrics, and per-configuration "
        "results. The plots show reliability, precision versus coverage, and early accuracy.",
    ])
    return "\n".join(lines) + "\n"


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("output_dir", type=Path)
    args = parser.parse_args()
    (args.output_dir / "step6-summary.md").write_text(render(args.output_dir))


if __name__ == "__main__":
    main()
