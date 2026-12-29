"""Compare probe deadline misses with gaps in the independent modem sampler."""

import json
from itertools import pairwise
from pathlib import Path
import sys


def audit(folder):
    start = json.loads((folder / "run.json").read_text())["start_s"]
    with (folder / "modem.jsonl").open() as source:
        times = sorted(set(json.loads(line)["t"] for line in source))
    gaps = [(a, b) for a, b in pairwise(times) if b - a > .35]
    probes = {}
    with (folder / "decisions.jsonl").open() as source:
        for line in source:
            row = json.loads(line)
            if "probe" in row:
                probe = row["probe"]
                probes[probe["sequence"]] = probe
    late = [p["sent_at"] - start for p in probes.values() if not p["timing_valid"]]
    overlap = sum(any(a <= t <= b + .15 for a, b in gaps) for t in late)
    print(folder, len(probes), len(late), overlap, max(b-a for a,b in pairwise(times)))


if __name__ == "__main__":
    for path in sys.argv[1:]:
        audit(Path(path))
