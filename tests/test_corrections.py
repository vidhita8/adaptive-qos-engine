import json
import sqlite3
import tempfile
import unittest
from contextlib import closing
from datetime import datetime, timedelta, timezone
from pathlib import Path

from experiments.ml.corrections import CorrectionStore


class CorrectionStoreTest(unittest.TestCase):
    def test_export_and_immutability(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            database = root / "audit.sqlite3"
            store = CorrectionStore(database, reserved_configurations={"reserved"})
            for config_id in ("live", "reserved", "pending"):
                prediction = store.record_prediction(
                    flow_key=f"live-{config_id}", config_id=config_id,
                    model_version="model-1", label="bulk", confidence=0.8, feature_hash="abc",
                )
                correction = store.correct(prediction, label="gaming", corrector="reviewer")
                with self.assertRaises(ValueError):
                    store.transition(correction, status="applied", actor="reviewer")
                if config_id != "pending":
                    store.transition(correction, status="approved", actor="reviewer")

            expiry = datetime.now(timezone.utc) + timedelta(minutes=5)
            with self.assertRaises(ValueError):
                store.apply_override(1, target="wrong", expires_at=expiry, actor="reviewer")
            override = store.apply_override(
                1, target="live-live", expires_at=expiry, actor="reviewer"
            )
            self.assertEqual(store.active_overrides()[0]["id"], override)
            destination = root / "feedback.json"
            manifest = store.export_feedback(destination, dataset_version="feedback-v1")
            self.assertEqual(manifest["records"], 1)
            exported = json.loads(destination.read_text())["feedback"][0]
            self.assertEqual(exported["config_id"], "live")
            self.assertEqual(exported["predicted_label"], "bulk")
            self.assertEqual(exported["corrected_label"], "gaming")
            with closing(sqlite3.connect(database)) as connection:
                with self.assertRaises(sqlite3.IntegrityError):
                    connection.execute("UPDATE predictions SET label = 'gaming'")
                with self.assertRaises(sqlite3.IntegrityError):
                    connection.execute("DELETE FROM correction_events")
