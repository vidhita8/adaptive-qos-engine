"""Run the capacity loop from an iterator of dedicated probe records."""

from collections import deque
from dataclasses import asdict

from controller.capacity import CapacityEstimator, State
from controller.rate_applier import INTERFACES


def run(probes, settings, telemetry, applier, log, *, controller="adaptive"):
    estimators = {
        direction: CapacityEstimator(direction, settings[direction])
        for direction in INTERFACES
    }
    history = {direction: deque() for direction in INTERFACES}
    last_update = {direction: float("-inf") for direction in INTERFACES}
    estimate = {direction: config.initial_mbps for direction, config in settings.items()}
    try:
        for probe in probes:
            for direction, sample in telemetry.observations(
                probe["timestamp"], applier.applied, probe
            ):
                decision = estimators[direction].update(sample)
                record = asdict(decision)
                record["probe"] = probe
                if controller != "adaptive":
                    old = estimate[direction]
                    observations = history[direction]
                    now = sample.timestamp
                    observations.append((now, sample.delivered_mbps))
                    while observations[0][0] < now - 2:
                        observations.popleft()
                    config = settings[direction]
                    if controller == "throughput" and now - last_update[direction] >= 1:
                        estimate[direction] = max(
                            config.min_mbps,
                            min(config.max_mbps, max(rate for _, rate in observations)),
                        ) if len(observations) >= 10 else old
                        if len(observations) >= 10:
                            last_update[direction] = now
                    shaped = (applier.applied[direction] if controller == "static"
                              else estimate[direction] * config.operating_ratio)
                    record.update(old_estimate_mbps=old, estimate_mbps=estimate[direction],
                                  shaped_rate_mbps=shaped, state=State.TRACKING,
                                  reason=controller)
                try:
                    record["applied_mbps"] = applier.apply(
                        direction, record["shaped_rate_mbps"],
                        emergency=record["state"] == State.SAFE,
                    )
                except Exception as error:
                    record["apply_error"] = str(error)
                    raise
                finally:
                    log(record)
    finally:
        # Handles orderly termination and Python exceptions. An external
        # supervisor must handle termination without cleanup, such as SIGKILL.
        errors = []
        for direction in INTERFACES:
            try:
                applier.apply(direction, settings[direction].safe_mbps, emergency=True)
            except Exception as error:
                errors.append(error)
        if errors:
            raise ExceptionGroup("Unable to apply SAFE rates", errors)
