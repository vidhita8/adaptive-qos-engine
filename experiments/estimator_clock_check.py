"""Measure scheduler wakeups in isolation at the Step 7 probe cadence."""

import json
import os
from time import monotonic_ns, sleep


def measure(count):
    start = monotonic_ns()
    for i in range(1, count + 1):
        deadline = start + i * 100_000_000
        sleep(max(0, deadline - monotonic_ns()) / 1e9)
        yield (monotonic_ns() - deadline) / 1e6


if __name__ == "__main__":
    delays = list(measure(750))
    misses = sum(x > 25 for x in delays)
    print(json.dumps(dict(samples=len(delays), late=misses, worst_ms=max(delays),
                          cpus=sorted(os.sched_getaffinity(0)), policy=os.sched_getscheduler(0))))
    raise SystemExit(int(bool(misses)))
