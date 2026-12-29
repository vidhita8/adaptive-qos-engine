"""Plot the first complete timing-valid block for each estimator scenario."""

import argparse
import csv
import json
from pathlib import Path

import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt

from experiments.estimator_report import read_jsonl, score


def plot_trial(path, output):
    details = json.loads((path / "run.json").read_text())
    rows = [row for row in read_jsonl(path / "decisions.jsonl")
            if "direction" in row and "applied_mbps" in row]
    for row in rows:
        row["elapsed"] = row["timestamp"] - details["start_s"]
    figure, axes = plt.subplots(3, 1, figsize=(8, 8), sharex=True)
    for axis, direction in zip(axes[:2], ("upload", "download"), strict=True):
        selected = [row for row in rows if row["direction"] == direction]
        changes = [event for event in details["events"] if event["kind"] == "capacity"]
        axis.step([0, *[e["t"] for e in changes], details["duration_s"]],
                  [details["initial_mbps"][direction], *[e[f"{direction}_mbps"] for e in changes],
                   changes[-1][f"{direction}_mbps"] if changes else details["initial_mbps"][direction]],
                  where="post", label="Ground truth", color="black")
        for key, label in (("estimate_mbps", "Estimate"), ("applied_mbps", "Shaped rate")):
            axis.plot([row["elapsed"] for row in selected], [row[key] for row in selected],
                      label=label)
        axis.set_ylabel(f"{direction.title()} Mbps")
        axis.legend()
    with (path / "call.csv").open() as handle:
        rows = [row for row in csv.DictReader(handle) if row["rtt_ms"]]
    axes[2].plot([float(row["measurement_seconds"]) for row in rows],
                 [float(row["rtt_ms"]) for row in rows], label="Call RTT")
    axes[2].set(xlabel="Elapsed seconds", ylabel="Latency (ms)")
    axes[2].legend()
    figure.suptitle(f"{details['scenario']} · {details['mode']} · block {path.parent.name}")
    figure.tight_layout()
    figure.savefig(output, dpi=135)
    plt.close(figure)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("runs", type=Path)
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    args.output.mkdir(parents=True, exist_ok=True)
    for scenario in sorted(args.runs.iterdir()):
        if not scenario.is_dir():
            continue
        for block in sorted(scenario.iterdir()):
            paths = sorted(path.parent for path in block.glob("*/run.json"))
            if len(paths) != 4:
                continue
            if any((row := score(path))["invalid_probe_timing"] or not row["probe_count"]
                   for path in paths):
                continue
            for path in paths:
                plot_trial(path, args.output / f"{scenario.name}-{path.name}.png")
            break


if __name__ == "__main__":
    main()
