import json
import tempfile
import unittest
from pathlib import Path

from controller.rate_applier import RateApplier
from controller.capacity import CapacityEstimator, Observation, Settings, State
from experiments.estimator_scenarios import ScenarioStore
from experiments.estimator_simulator import FluidQueue, Tick, simulate


class EstimatorTests(unittest.TestCase):
    def test_low_demand_holds_and_labels_a_lower_bound(self):
        estimator = CapacityEstimator("upload", Settings(100))
        results = list(simulate(estimator, [Tick(100, 5)] * 40))
        _, decision = results[-1]
        self.assertEqual(decision.state, State.HOLD)
        self.assertEqual(decision.observability, "lower_bound")
        self.assertEqual(decision.estimate_mbps, 100)

    def test_persistent_drop_causes_a_bounded_decrease(self):
        estimator = CapacityEstimator("download", Settings(100, mode="one_way"))
        trace = [Tick(100, 120)] * 150 + [Tick(20, 120)] * 48
        results = list(simulate(estimator, trace))
        decreases = [decision for _, decision in results[150:]
                     if decision.state == State.DECREASING]
        self.assertTrue(decreases)
        for decision in decreases:
            self.assertGreaterEqual(decision.estimate_mbps, 0.25 * decision.old_estimate_mbps)
            self.assertLess(decision.estimate_mbps, decision.old_estimate_mbps)

    def test_random_lost_sample_has_no_decrease(self):
        estimator = CapacityEstimator("upload", Settings(100))
        trace = [Tick(100, 10, jitter_ms=(-1) ** i * 2,
                      probe_available=(i % 17 != 0)) for i in range(100)]
        self.assertFalse(any(decision.state == State.DECREASING
                             for _, decision in simulate(estimator, trace)))

    def test_outage_and_counter_reset(self):
        estimator = CapacityEstimator("upload", Settings(100))
        results = list(simulate(estimator, [Tick(100, 5)] * 20 +
                                [Tick(100, 5, probe_available=False)] * 60))
        self.assertIn(State.DEGRADED, [decision.state for _, decision in results])
        self.assertEqual(results[-1][1].shaped_rate_mbps, 5)
        self.assertEqual(results[-1][1].state, State.SAFE)
        decision = estimator.update(Observation(9, 1, 5, counter_reset=True))
        self.assertEqual(decision.reason, "counter_reset")

    def test_fluid_queue_respects_buffer_and_drains(self):
        queue = FluidQueue()
        self.assertEqual(queue.advance(100, 20, 1), (20, 1200))
        self.assertEqual(queue.backlog_bytes, 3_000_000)
        queue.advance(0, 20, 2)
        self.assertEqual(queue.backlog_bytes, 0)

    def test_tuning_denies_held_out_before_opening_yaml(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            (root / "scenario-splits.json").write_text(
                '{"dev": {}, "held_out": {"blocked": "unused"}, "reserved": {}}'
            )
            store = ScenarioStore(root, root / "access.jsonl")
            with self.assertRaises(PermissionError):
                store.load("blocked", phase="tuning", run_id="synthetic-test")
            self.assertEqual(
                [json.loads(line)["status"] for line in store.access_log.read_text().splitlines()],
                ["attempt", "denied"],
            )

    def test_rate_applier_calls_router_only_is_idempotent_and_bounded(self):
        calls = []
        applier = RateApplier({"upload": 90, "download": 90},
                              execute=lambda argv, **kw: calls.append(argv))
        applier.configure_probe_priority()
        self.assertEqual(applier.apply("upload", 1), 22.5)
        count = len(calls)
        applier.apply("upload", 22.5)
        self.assertEqual(len(calls), count)
        self.assertTrue(all(command[:5] == ("ip", "netns", "exec", "qos-router", "tc")
                            for command in calls))
        self.assertEqual(applier.apply("upload", 5, emergency=True), 5)
