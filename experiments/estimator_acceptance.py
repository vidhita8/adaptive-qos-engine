"""Audit one Step 7 report against the frozen validation checklist."""

import argparse
import json
from collections import Counter, defaultdict
from pathlib import Path


MODES = {"one_way", "rtt", "static", "throughput"}
ADAPTIVE = {"one_way", "rtt"}


def accepted_runs(runs):
    blocks = defaultdict(dict)
    for run in runs:
        blocks[run["scenario"], run["block"]][run["mode"]] = run
    for block in blocks.values():
        if set(block) == MODES and all(
            row["probe_count"] and not row["invalid_probe_timing"] for row in block.values()
        ):
            yield from block.values()


def audit(report, allocation, split):
    expected = allocation[split]
    minimum = allocation["repetitions"]
    valid = report["summary"]["valid_blocks"]
    coverage = {
        scenario: {"required_blocks": minimum, "valid_blocks": valid.get(scenario, 0)}
        for scenario in expected
    }
    scenarios = defaultdict(list)
    for run in accepted_runs(report["runs"]):
        if run["scenario"] in expected and run["mode"] in ADAPTIVE:
            scenarios[run["scenario"]].append(run)

    false_decreases = {}
    for scenario in ("jitter", "loss"):
        for mode in ADAPTIVE:
            counts = [
                metrics["false_decreases"]
                for run in scenarios[scenario] if run["mode"] == mode
                for metrics in run["directions"].values()
                if metrics["false_decreases"] is not None
            ]
            false_decreases[f"{scenario}/{mode}"] = {
                "direction_runs": len(counts),
                "total": sum(counts) if counts else None,
            }

    square_wave = {}
    for mode in ADAPTIVE:
        settled = [
            event["settled"]["reversals_per_minute"]
            for run in scenarios["square-wave"] if run["mode"] == mode
            for metrics in run["directions"].values()
            for event in metrics["events"]
            if event["settled"]["reversals_per_minute"] is not None
        ]
        square_wave[mode] = {
            "settled_phases": len(settled),
            "phases_with_reversals": sum(value > 0 for value in settled) if settled else None,
            "peak_reversals_per_minute": max(settled, default=None),
        }

    state_cases = {}
    for scenario, required in (("low-demand", {"HOLD"}),
                               ("probe-outage", {"DEGRADED", "SAFE"})):
        for mode in ADAPTIVE:
            states = [
                set(metrics["observed_states"])
                for run in scenarios[scenario] if run["mode"] == mode
                for metrics in run["directions"].values()
            ]
            state_cases[f"{scenario}/{mode}"] = {
                "direction_runs": len(states),
                "observed_required_states": sum(required <= row for row in states),
                "unexpected_low_demand_decreases": sum("DECREASING" in row for row in states)
                if scenario == "low-demand" else None,
            }

    watchdog = Counter()
    for run in scenarios["estimator-crash"]:
        result = run.get("watchdog") or {}
        watchdog[f"{run['mode']}/runs"] += 1
        if result.get("worker_returncode") == -9 and result.get("applied_mbps") == {
            "upload": 5, "download": 5
        } and not result.get("errors"):
            watchdog[f"{run['mode']}/safe"] += 1

    drops = {
        key: metrics for key, metrics in report["summary"]["metrics"].items()
        if key.rsplit("/", 1)[-1] in {"detection_s", "convergence_s", "settled_mape", "peak_call_ms"}
    }
    comparisons = {
        key: metrics for key, metrics in report["summary"]["paired_differences"].items()
        if key.endswith("/peak_call_ms")
    }
    recovery = {}
    for mode in ADAPTIVE:
        for direction in ("upload", "download"):
            times = [
                event["convergence_s"]
                for run in scenarios["recovery"] if run["mode"] == mode
                for event in run["directions"][direction]["events"] if not event["drop"]
            ]
            recovery[f"{mode}/{direction}"] = {
                "observations": [value for value in times if value is not None],
                "censored": times.count(None),
            }
    return {
        "split": split,
        "allocation_complete": all(row["valid_blocks"] >= minimum for row in coverage.values()),
        "coverage": coverage,
        "false_decreases": false_decreases,
        "square_wave": square_wave,
        "state_cases": state_cases,
        "crash_watchdog": dict(watchdog),
        "drop_metrics": drops,
        "paired_peak_call_differences": comparisons,
        "recovery": recovery,
        "censored": report["summary"]["censored"],
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("report", type=Path)
    parser.add_argument("output", type=Path)
    parser.add_argument("--split", choices=("dev", "held_out", "reserved"), required=True)
    parser.add_argument("--allocation", type=Path, default=Path(
        "experiments/scenarios/estimator/scenario-splits.json"
    ))
    parser.add_argument("--require-complete", action="store_true")
    args = parser.parse_args()
    result = audit(json.loads(args.report.read_text()), json.loads(args.allocation.read_text()),
                   args.split)
    args.output.write_text(json.dumps(result, indent=2, sort_keys=True) + "\n")
    if args.require_complete and not result.get("allocation_complete"):
        raise SystemExit("Incomplete split. See coverage in the audit file.")


if __name__ == "__main__":
    main()
