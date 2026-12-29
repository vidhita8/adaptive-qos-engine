"""Apply bounded rates to the router's existing HTB hierarchy."""

import math
import subprocess

from traffic.capacity_probe import PORT

INTERFACES = {"upload": "r-wan", "download": "ifb0"}
CLASSES = (("1:10", .15, 0), ("1:20", .30, 1), ("1:30", .10, 2), ("1:40", .05, 3))


class RateApplier:
    def __init__(self, applied, *, minimum=1, maximum=1000, max_change=.75,
                 dry_run=False, execute=subprocess.run):
        if not 0 < minimum <= maximum or not 0 < max_change < 1:
            raise ValueError("Invalid rate limits")
        if set(applied) != set(INTERFACES) or not all(
            minimum <= rate <= maximum for rate in applied.values()
        ):
            raise ValueError("Initial applied rates must cover both directions within bounds")
        self.applied = dict(applied)
        self.minimum = minimum
        self.maximum = maximum
        self.max_change = max_change
        self.dry_run = dry_run
        self.execute = execute

    def _tc(self, *args):
        if not self.dry_run:
            self.execute(("ip", "netns", "exec", "qos-router", "tc", *args),
                         check=True, capture_output=True, text=True, timeout=5)

    def _configure(self, interface, mbps):
        if self.dry_run:
            return
        commands = []
        ceiling = f"{round(mbps * 1000)}kbit"
        commands.append(("class", "replace", "dev", interface, "parent", "1:", "classid",
                 "1:1", "htb", "rate", ceiling, "ceil", ceiling))
        for class_id, fraction, priority in CLASSES:
            floor = f"{max(1, round(mbps * 1000 * fraction))}kbit"
            commands.append(("class", "replace", "dev", interface, "parent", "1:1", "classid",
                     class_id, "htb", "rate", floor, "ceil", ceiling, "prio", str(priority)))
        batch = "".join(" ".join(args) + chr(10) for args in commands)
        self.execute(("ip", "netns", "exec", "qos-router", "tc", "-batch", "-"),
                     input=batch, check=True, capture_output=True, text=True, timeout=5)

    def configure_probe_priority(self):
        for direction, interface in INTERFACES.items():
            self._tc("class", "replace", "dev", interface, "parent", "1:", "classid",
                     "1:70", "htb", "rate", "128kbit", "ceil", "128kbit", "prio", "0")
            port_field = "dst_port" if direction == "upload" else "src_port"
            for priority, protocol in (("7", "ip"), ("8", "ipv6")):
                self._tc("filter", "replace", "dev", interface, "parent", "1:",
                         "protocol", protocol, "pref", priority, "flower", "ip_proto", "udp",
                         port_field, str(PORT), "classid", "1:70")

    def apply(self, direction, requested, *, emergency=False):
        if direction not in INTERFACES or not math.isfinite(requested):
            raise ValueError("Invalid direction or rate")
        previous = self.applied[direction]
        floor = self.minimum if emergency else max(self.minimum, previous * (1 - self.max_change))
        ceiling = self.maximum if emergency else min(self.maximum, previous * (1 + self.max_change))
        target = round(min(ceiling, max(floor, requested)), 3)
        if target == previous:
            return previous
        try:
            self._configure(INTERFACES[direction], target)
        except (OSError, subprocess.SubprocessError):
            self._configure(INTERFACES[direction], previous)
            raise
        self.applied[direction] = target
        return target

    def force_safe(self, direction, requested):
        if direction not in INTERFACES or not self.minimum <= requested <= self.maximum:
            raise ValueError("Invalid SAFE direction or rate")
        target = round(requested, 3)
        self._configure(INTERFACES[direction], target)
        self.applied[direction] = target
        return target
