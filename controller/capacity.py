"""Deterministic bidirectional WAN capacity estimation from router observations."""

from collections import deque
from dataclasses import dataclass
from enum import StrEnum
from math import isfinite
from statistics import median, quantiles
from typing import Literal

Direction = Literal["upload", "download"]


class State(StrEnum):
    INIT = "INIT"
    TRACKING = "TRACKING"
    HOLD = "HOLD"
    DECREASING = "DECREASING"
    PROBING_UP = "PROBING_UP"
    DEGRADED = "DEGRADED"
    SAFE = "SAFE"


@dataclass(frozen=True)
class Settings:
    initial_mbps: float
    safe_mbps: float = 5.0
    min_mbps: float = 1.0
    max_mbps: float = 1000.0
    operating_ratio: float = 0.90
    max_fractional_change: float = 0.75
    cooldown_s: float = 2.0
    degraded_after_s: float = 1.0
    safe_after_s: float = 5.0
    idle_after_s: float = 60.0
    mode: Literal["rtt", "one_way"] = "rtt"

    def __post_init__(self):
        values = tuple(value for key, value in vars(self).items() if key != "mode")
        if not all(map(isfinite, values)):
            raise ValueError("Settings must be finite")
        if not 0 < self.min_mbps <= self.safe_mbps <= self.max_mbps:
            raise ValueError("SAFE rate must be within configured bounds")
        if not self.min_mbps <= self.initial_mbps <= self.max_mbps:
            raise ValueError("Initial estimate must be within configured bounds")
        if not 0 < self.operating_ratio <= 1 or not 0 < self.max_fractional_change < 1:
            raise ValueError("Invalid operating ratio or update bound")
        if not 0 < self.degraded_after_s < self.safe_after_s:
            raise ValueError("Outage limits must be positive and ordered")
        if self.cooldown_s < 0 or self.idle_after_s <= 0 or self.mode not in {"rtt", "one_way"}:
            raise ValueError("Invalid cooldown, idle timeout, or probe mode")


@dataclass(frozen=True)
class Observation:
    timestamp: float
    delivered_mbps: float
    shaped_rate_mbps: float
    rtt_ms: float | None = None
    upload_delay_ms: float | None = None
    download_delay_ms: float | None = None
    probe_loss: bool = False
    backlog_bytes: int = 0
    drops: int = 0
    telemetry_valid: bool = True
    counter_reset: bool = False


@dataclass(frozen=True)
class Decision:
    direction: Direction
    estimate_mbps: float
    shaped_rate_mbps: float
    state: State
    observability: Literal["saturated", "lower_bound"]
    reason: str
    timestamp: float
    old_estimate_mbps: float
    observation: Observation


class CapacityEstimator:
    def __init__(self, direction: Direction, settings: Settings):
        if direction not in {"upload", "download"}:
            raise ValueError("Unknown direction")
        self.direction = direction
        self.settings = settings
        self.estimate = settings.initial_mbps
        self.state = State.INIT
        self.started = self.last_timestamp = self.last_reply = None
        self.last_change = self.last_decrease = self.last_utilized = float("-inf")
        self.delays = deque()
        self.recent_delays = deque(maxlen=5)
        self.recent_rates = deque()

    def update(self, sample: Observation) -> Decision:
        now = sample.timestamp
        if not isfinite(now) or self.last_timestamp is not None and now <= self.last_timestamp:
            raise ValueError("Observation time must increase monotonically")
        if not all(isfinite(value) and value >= 0 for value in (
            sample.delivered_mbps, sample.shaped_rate_mbps, sample.backlog_bytes, sample.drops
        )) or sample.shaped_rate_mbps == 0:
            raise ValueError("Invalid router telemetry")
        self.last_timestamp = now
        if self.started is None:
            self.started = self.last_utilized = now
        cfg = self.settings
        old = self.estimate
        shaped = sample.shaped_rate_mbps
        utilized = sample.delivered_mbps >= 0.8 * shaped or sample.backlog_bytes > 0

        def finish(state, reason, *, rate=None, is_saturated=utilized):
            self.state = state
            return Decision(
                self.direction, self.estimate,
                max(cfg.min_mbps, min(cfg.max_mbps, self.estimate * cfg.operating_ratio))
                if rate is None else rate,
                state, "saturated" if is_saturated else "lower_bound", reason, now, old, sample,
            )

        delay = sample.rtt_ms
        if cfg.mode == "one_way":
            delay = sample.upload_delay_ms if self.direction == "upload" else sample.download_delay_ms
        reply = not sample.probe_loss and delay is not None and isfinite(delay) and delay >= 0
        if reply:
            self.last_reply = now
        outage = now - (self.last_reply if self.last_reply is not None else self.started)
        if not sample.telemetry_valid or sample.counter_reset or outage >= cfg.safe_after_s:
            self.delays.clear()
            self.recent_delays.clear()
            self.recent_rates.clear()
            self.estimate = cfg.safe_mbps
            reason = ("counter_reset" if sample.counter_reset else
                      "missing_interface" if not sample.telemetry_valid else "probe_outage")
            return finish(State.SAFE, reason, rate=cfg.safe_mbps, is_saturated=False)
        if outage >= cfg.degraded_after_s:
            return finish(State.DEGRADED, "probe_outage", rate=shaped, is_saturated=False)
        if utilized:
            self.last_utilized = now
        self.recent_rates.append((now, sample.delivered_mbps))
        while self.recent_rates[0][0] < now - 1.5:
            self.recent_rates.popleft()
        if reply:
            self.delays.append((now, delay))
            self.recent_delays.append(delay)
        while self.delays and self.delays[0][0] < now - 45:
            self.delays.popleft()
        if len(self.delays) < 10:
            return finish(State.INIT, "insufficient_delay_baseline", rate=shaped, is_saturated=False)

        percentiles = quantiles((value for _, value in self.delays), n=20, method="inclusive")
        baseline, lower_quartile, upper_quartile = percentiles[0], percentiles[4], percentiles[14]
        inflated = median(self.recent_delays) - baseline > max(5, 3 * (upper_quartile - lower_quartile))
        cooled = now - self.last_decrease >= cfg.cooldown_s
        if reply and inflated and cooled:
            candidate = 0.9 * max(rate for _, rate in self.recent_rates)
            if candidate < 0.98 * old:
                self.estimate = max(cfg.min_mbps, old * (1 - cfg.max_fractional_change), candidate)
                self.last_change = self.last_decrease = now
                return finish(State.DECREASING, "persistent_delay_inflation")
        if not utilized:
            if now - self.last_utilized >= cfg.idle_after_s and now - self.last_change >= 1:
                self.estimate = max(cfg.safe_mbps, old * 0.98) if old > cfg.safe_mbps else old
                self.last_change = now
            return finish(State.HOLD, "underutilized")
        if reply and not inflated and cooled and now - self.last_change >= 1:
            self.estimate = min(cfg.max_mbps, old * (1 + min(0.02, cfg.max_fractional_change)))
            self.last_change = now
            return finish(State.PROBING_UP, "healthy_and_utilized")
        return finish(State.TRACKING, "cooldown_or_waiting_for_evidence")
