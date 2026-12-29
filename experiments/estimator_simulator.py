"""Fluid-queue model for synthetic pre-tuning tests."""

from dataclasses import dataclass

from controller.capacity import CapacityEstimator, Observation


@dataclass(frozen=True)
class Tick:
    capacity_mbps: float
    demand_mbps: float
    base_delay_ms: float = 10.0
    jitter_ms: float = 0.0
    probe_available: bool = True


@dataclass
class FluidQueue:
    limit_bytes: float = 3_000_000
    backlog_bytes: float = 0

    def advance(self, incoming_mbps, capacity_mbps, step_s):
        available = self.backlog_bytes + incoming_mbps * step_s * 125_000
        delivered = min(available, capacity_mbps * step_s * 125_000)
        self.backlog_bytes = min(self.limit_bytes, available - delivered)
        return delivered / (step_s * 125_000), self.backlog_bytes / (capacity_mbps * 125)


def simulate(estimator: CapacityEstimator, trace, step_s=0.1):
    """Feed observed rates and delay to the estimator; retain truth in the harness."""
    modem = FluidQueue()
    shaped = estimator.settings.initial_mbps * estimator.settings.operating_ratio
    for index, tick in enumerate(trace, start=1):
        rate, queue_delay = modem.advance(min(shaped, tick.demand_mbps), tick.capacity_mbps, step_s)
        delay = max(0, tick.base_delay_ms + tick.jitter_ms + queue_delay)
        sample = Observation(
            index * step_s, rate, shaped, rtt_ms=delay + tick.base_delay_ms,
            upload_delay_ms=delay, download_delay_ms=delay,
            probe_loss=not tick.probe_available,
        )
        decision = estimator.update(sample)
        shaped = decision.shaped_rate_mbps
        yield tick, decision
