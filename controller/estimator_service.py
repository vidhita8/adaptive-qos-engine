"""Run or supervise the isolated testbed capacity estimator."""

import argparse
import json
import os
import subprocess
import sys

from controller.capacity import Settings
from controller.estimator_loop import run
from controller.rate_applier import INTERFACES, RateApplier
from controller.router_telemetry import RouterTelemetry


def log(record):
    print(json.dumps(record), flush=True)


def probe_records(address, ipv6, count):
    cpu = os.environ.get("QOS_ESTIMATOR_PROBE_CPU")
    affinity = ["taskset", "-c", cpu] if cpu is not None else []
    command = [
        "ip", "netns", "exec", "qos-router", *affinity, "chrt", "-r", "10",
        sys.executable, "-m", "traffic.capacity_probe", "probe", address,
        "--count", str(count),
    ]
    if ipv6:
        command.append("--ipv6")
    with subprocess.Popen(command, stdout=subprocess.PIPE, text=True) as process:
        try:
            if process.stdout is None:
                raise RuntimeError("Unable to read probe telemetry")
            for line in process.stdout:
                yield json.loads(line)
            if process.wait():
                raise RuntimeError("Capacity prober failed")
        finally:
            if process.poll() is None:
                process.terminate()
                process.wait(timeout=5)


def supervise(command, applier, safe_mbps):
    """Use a separate process so SIGKILL in the worker cannot skip SAFE."""
    result = subprocess.run(command, check=False)
    errors = []
    for direction in INTERFACES:
        try:
            # The worker could have altered the actual HTB rate, so force
            # reapplication even when the supervisor's initial state was SAFE.
            applier.force_safe(direction, safe_mbps)
        except Exception as error:
            errors.append(error)
    log({"event": "watchdog_safe", "worker_returncode": result.returncode,
         "applied_mbps": applier.applied, "errors": list(map(str, errors))})
    if errors:
        raise ExceptionGroup("Watchdog could not apply SAFE rates", errors)
    return 128 - result.returncode if result.returncode < 0 else result.returncode


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("address")
    parser.add_argument("--initial-upload", required=True, type=float)
    parser.add_argument("--initial-download", required=True, type=float)
    parser.add_argument("--safe-rate", type=float, default=5)
    parser.add_argument("--mode", choices=("rtt", "one_way"), default="rtt")
    parser.add_argument("--controller", choices=("adaptive", "static", "throughput"), default="adaptive")
    parser.add_argument("--ipv6", action="store_true")
    parser.add_argument("--count", type=int, default=750)
    parser.add_argument("--worker", action="store_true", help=argparse.SUPPRESS)
    args = parser.parse_args()
    if os.geteuid() != 0:
        parser.error("Router testbed control requires root")
    settings = {
        direction: Settings(initial, safe_mbps=args.safe_rate, mode=args.mode)
        for direction, initial in (
            ("upload", args.initial_upload), ("download", args.initial_download)
        )
    }
    rates = {
        direction: max(config.min_mbps, config.initial_mbps * (0.95 if args.controller == "static" else config.operating_ratio))
        for direction, config in settings.items()
    }
    applier = RateApplier(rates)
    if args.worker:
        log({"event": "worker_start", "pid": os.getpid()})
        applier.configure_probe_priority()
        with_probes = probe_records(args.address, args.ipv6, args.count)
        try:
            run(with_probes, settings, RouterTelemetry(), applier, log, controller=args.controller)
        finally:
            with_probes.close()
        return 0
    return supervise([sys.executable, "-m", __spec__.name, *sys.argv[1:], "--worker"],
                     applier, args.safe_rate)


if __name__ == "__main__":
    sys.exit(main())
