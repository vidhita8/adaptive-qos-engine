"""Router-local counter sampling for the capacity estimator."""

import json
import subprocess
from dataclasses import dataclass

from controller.capacity import Observation
from controller.rate_applier import INTERFACES


@dataclass(frozen=True)
class Counters:
    bytes: int
    backlog: int
    drops: int


class RouterTelemetry:
    def __init__(self, execute=subprocess.run):
        self.execute = execute
        self.previous = {}

    def _json(self, *command):
        result = self.execute(
            ("ip", "netns", "exec", "qos-router", *command),
            check=True, capture_output=True, text=True, timeout=2,
        )
        return json.loads(result.stdout)

    def read(self):
        links = self._json("ip", "-s", "-j", "link", "show")
        by_name = {link["ifname"]: link for link in links}
        result = {}
        for direction, interface in INTERFACES.items():
            if interface not in by_name:
                continue
            link = by_name[interface]
            # r-wan TX and IFB RX are router-local proxies. TX is measured
            # before the modem and can include bytes later lost there.
            stats = link["stats64"] if "stats64" in link else link["stats"]
            counter = stats["tx" if direction == "upload" else "rx"]["bytes"]
            qdiscs = self._json("tc", "-s", "-j", "qdisc", "show", "dev", interface)
            root = next((qdisc for qdisc in qdiscs if qdisc.get("root")), {})
            if root.get("kind") != "htb":
                continue
            result[direction] = Counters(counter, root.get("backlog", 0), root.get("drops", 0))
        return result

    def observations(self, timestamp, rates, probe):
        try:
            counters = self.read()
        except (OSError, subprocess.SubprocessError, ValueError, KeyError):
            counters = {}
        for direction in INTERFACES:
            current = counters.get(direction)
            previous = self.previous.get(direction)
            received = 0.0
            reset = False
            if current is not None and previous is not None:
                then, old = previous
                delta = current.bytes - old.bytes
                reset = delta < 0 or current.drops < old.drops
                if not reset and timestamp > then:
                    received = delta * 8 / ((timestamp - then) * 1e6)
            if current is not None:
                self.previous[direction] = timestamp, current
            else:
                self.previous.pop(direction, None)
            yield direction, Observation(
                timestamp, received, rates[direction],
                rtt_ms=probe.get("rtt_ms"),
                upload_delay_ms=probe.get("upload_delay_ms"),
                download_delay_ms=probe.get("download_delay_ms"),
                probe_loss=probe.get("probe_loss", True),
                backlog_bytes=current.backlog if current else 0,
                drops=current.drops if current else 0,
                telemetry_valid=current is not None,
                counter_reset=reset,
            )
