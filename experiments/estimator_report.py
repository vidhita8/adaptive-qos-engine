"""Score per-run Step 7 metrics and paired block bootstrap intervals."""

import argparse
from collections import defaultdict
import csv
import json
from pathlib import Path

import numpy as np


def read_jsonl(path):
    with path.open() as source:
        for line in source:
            try:
                yield json.loads(line)
            except json.JSONDecodeError:
                # A killed worker can leave a partial record or a traceback.
                continue


def latency(path, start, end):
    with path.open() as source:
        rows = [row for row in csv.DictReader(source)
                if start <= float(row["measurement_seconds"]) < end]
    values = [float(row["rtt_ms"]) for row in rows if row["rtt_ms"]]
    return {
        "received": len(values), "sent": len(rows),
        "peak_ms": max(values, default=None),
        "p95_ms": float(np.percentile(values, 95)) if values else None,
        "p99_ms": float(np.percentile(values, 99)) if values else None,
    }


def converged(rows, truth, event):
    start = None
    last = None
    for row in rows:
        then = row["t"]
        if abs(row["estimate_mbps"] - truth) > .10 * truth:
            start = last = None
            continue
        if last is None or then - last > .5:
            start = then
        last = then
        if last - start >= 2:
            return start - event
    return None


def phase(rows, truth):
    shaped = np.asarray([row["applied_mbps"] for row in rows])
    estimates = np.asarray([row["estimate_mbps"] for row in rows])
    time = np.asarray([row["t"] for row in rows])
    differences = np.diff(shaped)
    changed = differences[np.abs(differences) >= .001]
    duration = time[-1] - time[0] if len(time) > 1 else 0
    return {
        "samples": len(rows),
        "mape": float(np.mean(np.abs(estimates - truth)) / truth) if rows else None,
        "overshoot_mbps_seconds": float(np.dot(np.maximum(shaped[:-1] - truth, 0),
                                              np.diff(time))) if duration else None,
        "utilization_loss": float(np.mean(np.maximum(truth - shaped, 0)) / truth)
        if rows else None,
        "shaped_std_mbps": float(shaped.std()) if rows else None,
        "changes_per_minute": float(60 * len(changed) / duration) if duration else None,
        "reversals_per_minute": float(60 * np.count_nonzero(changed[1:] * changed[:-1] < 0)
                                      / duration) if duration else None,
    }


def score(directory):
    meta = json.loads((directory / "run.json").read_text())
    decisions = [row for row in read_jsonl(directory / "decisions.jsonl")
                 if "direction" in row and "applied_mbps" in row]
    for row in decisions:
        row["t"] = row["timestamp"] - meta["start_s"]
    probes = {row["probe"]["sequence"]: row["probe"] for row in decisions if "probe" in row}
    invalid = sum(not probe["timing_valid"] for probe in probes.values())
    modem = list(read_jsonl(directory / "modem.jsonl"))
    direction_metrics = {}
    events = [event for event in meta["events"] if event["kind"] == "capacity"]
    initial = meta["initial_mbps"]
    for direction in ("upload", "download"):
        rows = [row for row in decisions if row["direction"] == direction]
        metrics = []
        truth = initial[direction]
        for index, event in enumerate(events):
            new = event[f"{direction}_mbps"]
            start = event["t"]
            stop = events[index + 1]["t"] if index + 1 < len(events) else meta["duration_s"]
            matching = [row for row in rows if start <= row["t"] < stop]
            drop = new < truth
            decreased = next((row["t"] - start for row in matching
                              if row["estimate_mbps"] < row["old_estimate_mbps"]), None)
            queue = max((
                qdisc.get("backlog", 0) * .008 / new
                for entry in modem if entry["direction"] == direction
                and start <= entry["t"] < min(stop, start + 10)
                for qdisc in entry["qdiscs"] if qdisc.get("kind") == "netem"
            ), default=None)
            metrics.append({
                "event_s": start, "capacity_mbps": new, "drop": drop,
                "detection_s": decreased if drop else None,
                "convergence_s": converged(matching, new, start) if meta["mode"] != "static" else None,
                "call": latency(directory / "call.csv", start, min(stop, start + 10)),
                "game": latency(directory / "game.csv", start, min(stop, start + 10)),
                "peak_modem_queue_ms": queue,
                "transition": phase([row for row in matching if row["t"] < start + 10], new),
                "settled": phase([row for row in matching if row["t"] >= start + 10], new),
            })
            truth = new
        impairment = [event["t"] for event in meta["events"] if event["kind"] == "impairment"]
        first = min(impairment, default=meta["duration_s"])
        false_decreases = sum(row["t"] >= first and row["t"] < meta["duration_s"]
                              and row["estimate_mbps"] < row["old_estimate_mbps"]
                              and row["state"] != "SAFE" for row in rows)
        exposure = meta["duration_s"] - first
        direction_metrics[direction] = {
            "events": metrics,
            "before_first_change": phase(
                [row for row in rows if row["t"] < min([e["t"] for e in events] + [first])],
                initial[direction],
            ),
            "false_decreases": false_decreases if impairment and not events else None,
            "false_decreases_per_hour": false_decreases * 3600 / exposure
            if exposure and not events else None,
            "observed_states": sorted({row["state"] for row in rows}),
        }
    bulk = {}
    for path in directory.glob("bulk-*.json"):
        stats = json.loads(path.read_text())
        bulk[path.stem] = stats.get("end", {}).get("sum_received", {}).get("bits_per_second")
    return {
        **meta, "block": directory.parent.name, "directions": direction_metrics,
        "probe_count": len(probes), "invalid_probe_timing": invalid,
        "max_probe_lateness_ms": max((p["send_lateness_ms"] for p in probes.values()), default=None),
        "probe_overhead_bps": sum(p["ip_bytes"] for p in probes.values()) * 8 / meta["duration_s"],
        "bulk_bits_per_second": bulk,
        "watchdog": next((row for row in read_jsonl(directory / "decisions.jsonl")
                          if row.get("event") == "watchdog_safe"), None),
    }


def intervals(values, rng):
    values = np.asarray(values, dtype=float)
    if not len(values):
        return {"count": 0, "median": None, "ci95": None}
    sample = rng.choice(values, size=(10000, len(values)), replace=True)
    return {"count": len(values), "median": float(np.median(values)),
            "ci95": np.percentile(np.median(sample, axis=1), [2.5, 97.5]).tolist()}


def summarize(runs):
    groups = defaultdict(dict)
    for run in runs:
        groups[run["scenario"], run["block"]][run["mode"]] = run
    values = defaultdict(list)
    paired = defaultdict(list)
    censored = defaultdict(int)
    valid_blocks = defaultdict(int)
    rejected_blocks = defaultdict(int)
    for (name, _), block in sorted(groups.items()):
        if set(block) != {"static", "throughput", "one_way", "rtt"} or any(
            run["invalid_probe_timing"] or not run["probe_count"] for run in block.values()
        ):
            rejected_blocks[name] += 1
            continue
        valid_blocks[name] += 1
        comparison = defaultdict(dict)
        for mode, run in block.items():
            for direction, metrics in run["directions"].items():
                fields = defaultdict(list)
                if metrics["false_decreases"] is not None:
                    fields["false_decreases"].append(metrics["false_decreases"])
                for event in metrics["events"]:
                    if event["drop"]:
                        for key in ("detection_s", "convergence_s"):
                            if event[key] is None:
                                censored[name, direction, mode, key] += 1
                            else:
                                fields[key].append(event[key])
                        if event["call"]["peak_ms"] is not None:
                            fields["peak_call_ms"].append(event["call"]["peak_ms"])
                    if event["settled"]["mape"] is not None:
                        fields["settled_mape"].append(event["settled"]["mape"])
                for key, items in fields.items():
                    metric = float(np.median(items))
                    values[name, direction, mode, key].append(metric)
                    comparison[direction, key][mode] = metric
        for (direction, key), comparisons in comparison.items():
            for target in ("one_way", "rtt"):
                for baseline in ("static", "throughput"):
                    if target in comparisons and baseline in comparisons:
                        paired[name, direction, target, baseline, key].append(
                            comparisons[target] - comparisons[baseline]
                        )
    rng = np.random.default_rng(7102026)
    return {
        "valid_blocks": dict(valid_blocks), "rejected_blocks": dict(rejected_blocks),
        "metrics": {"/".join(key): intervals(items, rng) for key, items in sorted(values.items())},
        "paired_differences": {
            "/".join(key): intervals(items, rng) for key, items in sorted(paired.items())
        },
        "censored": {"/".join(key): count for key, count in sorted(censored.items())},
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("runs", type=Path)
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    runs = [score(path.parent) for path in sorted(args.runs.glob("*/*/*/run.json"))]
    if not runs:
        parser.error("No completed trials")
    args.output.write_text(json.dumps({"summary": summarize(runs), "runs": runs}, indent=2) + "\n")


if __name__ == "__main__":
    main()
