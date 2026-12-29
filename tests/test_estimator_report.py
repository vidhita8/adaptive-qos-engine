import unittest

from experiments.estimator_report import converged, phase, summarize


class EstimatorReportTest(unittest.TestCase):
    def test_convergence_requires_sustained_measurements(self):
        rows = [
            {"t": index / 10, "estimate_mbps": 19 if index not in {15, 36} else 40}
            for index in range(64)
        ]
        self.assertAlmostEqual(converged(rows, 20, 0), 3.7)
        self.assertIsNone(converged(rows[:35], 20, 0))

    def test_integrates_shaped_overshoot_and_calculates_estimate_error(self):
        measurements = [
            {"t": 0, "applied_mbps": 30, "estimate_mbps": 25},
            {"t": 1, "applied_mbps": 20, "estimate_mbps": 20},
            {"t": 2, "applied_mbps": 25, "estimate_mbps": 20},
        ]
        result = phase(measurements, 20)
        self.assertEqual(result["overshoot_mbps_seconds"], 10)
        self.assertAlmostEqual(result["mape"], 1 / 12)
        self.assertEqual(result["reversals_per_minute"], 30)

    def test_pairing_drops_a_block_if_any_controller_has_invalid_probe_timing(self):
        runs = [
            {"scenario": "drop", "block": "00", "mode": mode,
             "invalid_probe_timing": int(mode == "rtt"), "probe_count": 100}
            for mode in ("static", "throughput", "one_way", "rtt")
        ]
        result = summarize(runs)
        self.assertEqual(result["rejected_blocks"], {"drop": 1})
        self.assertEqual(result["paired_differences"], {})
