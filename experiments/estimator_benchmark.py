"""Run reproducible capacity estimator trials on the isolated Linux testbed."""

import argparse
from contextlib import ExitStack
import fcntl
import hashlib
import json
import os
from pathlib import Path
import random
import signal
import subprocess
import sys
import time

from experiments.estimator_scenarios import ScenarioStore

ROOT = Path(__file__).resolve().parents[1]
SCENARIOS = ROOT / "experiments/scenarios/estimator"
MODES = ("static", "throughput", "one_way", "rtt")
MODEM_LINKS = {"upload": "m-wan", "download": "m-lan"}


def command(*args, **kwargs):
    return subprocess.run(args, cwd=ROOT, check=True, **kwargs)


def ns(namespace, *args):
    return ("ip", "netns", "exec", f"qos-{namespace}", *args)


def checked(namespace, *args):
    return command(*ns(namespace, *args), capture_output=True, text=True).stdout


def start(stack, output, *args):
    stream = stack.enter_context(output.open("w"))
    process = subprocess.Popen(args, cwd=ROOT, stdout=stream, stderr=subprocess.STDOUT,
                               start_new_session=True)
    def cleanup():
        if process.poll() is None:
            os.killpg(process.pid, signal.SIGTERM)
            try:
                process.wait(timeout=3)
            except subprocess.TimeoutExpired:
                os.killpg(process.pid, signal.SIGKILL)
                process.wait(timeout=3)
    stack.callback(cleanup)
    return process


def rates(event):
    return {direction: event[f"{direction}_mbps"] for direction in MODEM_LINKS}


def set_modem(capacities):
    for direction, interface in MODEM_LINKS.items():
        checked("modem", "tc", "qdisc", "change", "dev", interface, "root", "handle",
                "1:", "tbf", "rate", f"{capacities[direction]}mbit", "burst", "128k",
                "limit", "3mb")


def impair(event):
    for interface in MODEM_LINKS.values():
        checked("modem", "tc", "qdisc", "change", "dev", interface, "parent", "1:1",
                "handle", "10:", "netem", "limit", "2048", "delay", "10ms",
                f"{event.get('jitter_ms', 2)}ms", "loss", f"{event.get('loss_pct', 0)}%")


def schedule(scenario):
    events = [(item["at_s"], "capacity", item) for item in scenario["capacity_events"][1:]]
    events += [(item["at_s"], "impairment", item) for item in scenario.get("impairments", [])]
    for outage in scenario.get("probe_outages", []):
        events += [(outage["start_s"], "stop_probe", {}), (outage["end_s"], "start_probe", {})]
    if "estimator_crash_at_s" in scenario:
        events.append((scenario["estimator_crash_at_s"], "crash", {}))
    return iter(sorted(events, key=lambda event: event[0]))


def worker_pid(path):
    with path.open() as source:
        for line in source:
            try:
                row = json.loads(line)
            except ValueError:
                continue
            if row.get("event") == "worker_start":
                return row["pid"]
    raise RuntimeError("Worker PID not logged")


def worker_usage(pid):
    try:
        fields = Path(f"/proc/{pid}/stat").read_text().rsplit(")", 1)[1].split()
        return {
            "cpu_seconds": (int(fields[11]) + int(fields[12])) / os.sysconf("SC_CLK_TCK"),
            "rss_bytes": int(fields[21]) * os.sysconf("SC_PAGE_SIZE"),
        }
    except FileNotFoundError:
        return None


def trial(scenario, mode, seed, output):
    output.mkdir(parents=True, exist_ok=False)
    if command("ip", "netns", "list", capture_output=True, text=True).stdout.strip():
        raise RuntimeError("Expected an empty testbed namespace inventory")
    ipv6 = scenario["ip_version"] == 6
    address = "fd10:30::2" if ipv6 else "10.30.0.2"
    v6 = ("--ipv6",) if ipv6 else ()
    ratio = .95 if mode == "static" else .90
    initial = rates(scenario["capacity_events"][0])
    duration = scenario["duration_s"]
    decisions = output / "decisions.jsonl"
    start_ns = None
    metadata = {
        "scenario": scenario["name"], "mode": mode, "seed": seed,
        "duration_s": duration, "initial_mbps": initial, "events": [],
        "netem_prng": "kernel_default_unseeded",
        "probe_cpu": os.environ.get("QOS_ESTIMATOR_PROBE_CPU"),
        "workload_cpus": sorted(os.sched_getaffinity(0)),
    }
    with (output / "setup.log").open("w") as setup, ExitStack() as stack:
        stack.callback(command, str(ROOT / "testbed/down.sh"), stdout=setup)
        command(str(ROOT / "testbed/up.sh"), stdout=setup)
        set_modem(initial)
        impair({})
        command(str(ROOT / "qos/apply-static.sh"),
                f"{round(initial['download'] * ratio * 1000)}kbit", stdout=setup)
        if initial["upload"] != initial["download"]:
            from controller.rate_applier import RateApplier
            RateApplier(dict.fromkeys(MODEM_LINKS, initial["download"] * ratio)).force_safe(
                "upload", initial["upload"] * ratio
            )
        reflector = start(stack, output / "reflector.log", *ns(
            "isp", sys.executable, "-m", "traffic.capacity_probe", "reflect", address, *v6
        ))
        echo = start(stack, output / "echo.log", *ns(
            "isp", sys.executable, "-m", "traffic.udp_echo_server", *v6
        ))
        bulk = []
        if scenario["demand"] == "mixed_saturated":
            for port in (5201, 5202):
                start(stack, output / f"iperf-server-{port}.log",
                      *ns("isp", "iperf3", "-s", "-p", str(port)))
        start_ns = time.monotonic_ns() + 1_000_000_000
        latency_clients = []
        for device, port, frequency in (("call", 6001, 50), ("game", 6002, 30)):
            latency_clients.append(start(stack, output / f"{device}.log", *ns(
                device, sys.executable, "-m", "traffic.udp_echo_client", "--server", address,
                "--port", str(port), "--rate", str(frequency), "--duration", str(duration),
                "--measurement-start-ns", str(start_ns), "--output", str(output / f"{device}.csv"),
            )))
        time.sleep(max(0, (start_ns - time.monotonic_ns()) / 1e9))
        if any(process.poll() is not None for process in (reflector, echo)):
            raise RuntimeError("Probe or latency server terminated before measurement")
        if scenario["demand"] == "mixed_saturated":
            for port, device, flags in ((5201, "bulk", ()), (5202, "laptop", ("-R",))):
                bulk.append(start(stack, output / f"bulk-{port}.json", *ns(
                    device, "iperf3", "-c", address, "-p", str(port), "-t", str(duration),
                    "-P", "2", "-J", *flags,
                )))
        controller = "adaptive" if mode in {"rtt", "one_way"} else mode
        worker = start(stack, decisions, sys.executable, "-m", "controller.estimator_service",
                       address, "--initial-upload", str(initial["upload"]),
                       "--initial-download", str(initial["download"]), "--controller", controller,
                       "--mode", "one_way" if mode == "one_way" else "rtt", "--count",
                       str(round(duration * 10)), *v6)
        events = schedule(scenario)
        pending = next(events, None)
        end = start_ns / 1e9 + duration
        pid = None
        usage = []
        with (output / "modem.jsonl").open("w") as log:
            while time.monotonic() < end:
                now = time.monotonic() - start_ns / 1e9
                if pending is not None and now >= pending[0]:
                    at, kind, payload = pending
                    if kind == "capacity":
                        set_modem(rates(payload))
                    elif kind == "impairment":
                        impair(payload)
                    elif kind == "stop_probe":
                        reflector.send_signal(signal.SIGSTOP)
                    elif kind == "start_probe":
                        reflector.send_signal(signal.SIGCONT)
                    else:
                        os.kill(worker_pid(decisions), signal.SIGKILL)
                    metadata["events"].append({"t": now, "target_s": at, "kind": kind, **payload})
                    pending = next(events, None)
                for direction, link in MODEM_LINKS.items():
                    stats = json.loads(checked(
                        "modem", "tc", "-s", "-j", "qdisc", "show", "dev", link
                    ))
                    log.write(json.dumps({"t": now, "direction": direction, "qdiscs": stats}) + "\n")
                if pid is None:
                    try:
                        pid = worker_pid(decisions)
                    except RuntimeError:
                        pass
                if pid is not None and (sample := worker_usage(pid)) is not None:
                    usage.append(sample)
                time.sleep(.2)
        expected = 137 if "estimator_crash_at_s" in scenario else 0
        if worker.wait(timeout=15) != expected:
            raise RuntimeError("Unexpected estimator service exit")
        for process in bulk:
            if process.wait(timeout=15):
                raise RuntimeError("Bulk workload failed")
        for process in latency_clients:
            if process.wait(timeout=10):
                raise RuntimeError("Latency workload failed")
        for filename in ("call.csv", "game.csv"):
            if (output / filename).stat().st_size <= 150:
                raise RuntimeError(f"Missing latency measurements: {filename}")
    metadata["start_s"] = start_ns / 1e9
    metadata["worker_cpu_seconds_sampled"] = max((row["cpu_seconds"] for row in usage), default=None)
    metadata["worker_peak_rss_bytes_sampled"] = max((row["rss_bytes"] for row in usage), default=None)
    metadata["host_load_average"] = list(os.getloadavg())
    (output / "run.json").write_text(json.dumps(metadata, indent=2) + "\n")


def implementation_hashes():
    paths = [*sorted((ROOT / "controller").glob("*.py")),
             *sorted((ROOT / "qos").glob("*.sh")),
             *sorted((ROOT / "testbed").glob("*.sh")),
             ROOT / "testbed/topology.env",
             ROOT / "traffic/capacity_probe.py", ROOT / "traffic/udp_echo_client.py",
             ROOT / "traffic/udp_echo_server.py",
             Path(__file__), Path(__file__).with_name("estimator_report.py")]
    return {
        str(path.relative_to(ROOT)): hashlib.sha256(path.read_bytes()).hexdigest()
        for path in paths
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("phase", choices=("tuning", "held_out", "confirmation"))
    parser.add_argument("output", type=Path)
    parser.add_argument("--scenario", action="append")
    parser.add_argument("--blocks", type=int)
    parser.add_argument("--probe-cpu", type=int,
                        help="Reserve this virtual CPU from the benchmark workload")
    args = parser.parse_args()
    if os.geteuid() != 0:
        parser.error("The isolated testbed benchmark requires root")
    if args.phase != "tuning" and (args.scenario or args.blocks is not None):
        parser.error("Held-out/confirmation runs must use the full frozen allocation")
    for path in (SCENARIOS / "scenario-splits.json", ROOT / "docs/estimator-protocol.md"):
        relative = path.relative_to(ROOT)
        committed = command(
            "git", "-c", f"safe.directory={ROOT}", "show", f"HEAD:{relative}",
            capture_output=True,
        ).stdout
        if committed != path.read_bytes():
            parser.error(f"Commit {relative} before running the benchmark")
    output = args.output.resolve()
    output.mkdir(parents=True, exist_ok=True)
    store = ScenarioStore(SCENARIOS, output / "scenario-access.jsonl")
    split = {"tuning": "dev", "held_out": "held_out", "confirmation": "reserved"}[args.phase]
    repetitions = store.allocation["repetitions"] if args.blocks is None else args.blocks
    if repetitions < 1:
        parser.error("At least one block is required")
    seed_source = random.Random(store.allocation["seed"])
    hashes = implementation_hashes()
    with open("/tmp/qos-estimator-benchmark.lock", "a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        with (output / "benchmark-manifest.json").open("x") as file:
            json.dump({"phase": args.phase, "split_sha256": store.manifest_hash,
                       "implementation_sha256": hashes, "repetitions": repetitions}, file, indent=2)
        if args.probe_cpu is not None:
            available = os.sched_getaffinity(0)
            if args.probe_cpu not in available or len(available) < 2:
                parser.error("Probe isolation requires an available CPU and another CPU for workloads")
            os.environ["QOS_ESTIMATOR_PROBE_CPU"] = str(args.probe_cpu)
            os.sched_setaffinity(0, available - {args.probe_cpu})
        from experiments.estimator_report import score

        for name in args.scenario or list(store.allocation[split]):
            passed = 0
            invalid = 0
            while passed < repetitions and invalid <= 2:
                block = passed + invalid
                seed = seed_source.randrange(1, 2**31)
                order = list(MODES)
                seed_source.shuffle(order)
                cohort = []
                for mode in order:
                    run_id = f"{name}/{block:02d}/{mode}"
                    scenario = store.load(name, phase=args.phase, run_id=run_id)
                    print(f"Running {run_id}", flush=True)
                    directory = output / run_id
                    if implementation_hashes() != hashes:
                        raise RuntimeError("Estimator implementation changed after run start")
                    trial(scenario, mode, seed, directory)
                    cohort.append(score(directory))
                if any(row["invalid_probe_timing"] or not row["probe_count"] for row in cohort):
                    invalid += 1
                    print(f"Rejected timing-invalid block {name}/{block:02d}", flush=True)
                else:
                    passed += 1
            if passed < repetitions:
                (output / name / "incomplete.json").write_text(json.dumps(
                    {"valid_blocks": passed, "timing_invalid_blocks": invalid}, indent=2
                ) + "\n")


if __name__ == "__main__":
    main()
