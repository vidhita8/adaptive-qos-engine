"""Append-only prediction corrections and development feedback exports."""

import json
import sqlite3
from contextlib import closing
from datetime import datetime, timezone
from pathlib import Path

from experiments.ml.data import TRAFFIC_LABELS

SCHEMA = """
CREATE TABLE IF NOT EXISTS predictions (
    id INTEGER PRIMARY KEY, flow_key TEXT NOT NULL, config_id TEXT NOT NULL,
    model_version TEXT NOT NULL, label TEXT NOT NULL, confidence REAL NOT NULL,
    feature_hash TEXT NOT NULL, created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
);
CREATE TABLE IF NOT EXISTS corrections (
    id INTEGER PRIMARY KEY, prediction_id INTEGER NOT NULL REFERENCES predictions(id),
    label TEXT NOT NULL, corrector TEXT NOT NULL, scope TEXT NOT NULL,
    created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
);
CREATE TABLE IF NOT EXISTS correction_events (
    id INTEGER PRIMARY KEY, correction_id INTEGER NOT NULL REFERENCES corrections(id),
    status TEXT NOT NULL, actor TEXT NOT NULL,
    created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
);
CREATE TABLE IF NOT EXISTS runtime_overrides (
    id INTEGER PRIMARY KEY, correction_id INTEGER NOT NULL REFERENCES corrections(id),
    target TEXT NOT NULL, expires_at TEXT NOT NULL, actor TEXT NOT NULL
);
"""
TRANSITIONS = {"pending": {"approved", "rejected"}}


class CorrectionStore:
    def __init__(self, database: Path, *, reserved_configurations: set[str]):
        self.database = database
        self.reserved_configurations = frozenset(reserved_configurations)
        with closing(self._connect()) as connection, connection:
            connection.executescript(SCHEMA)
            for table in ("predictions", "corrections", "correction_events", "runtime_overrides"):
                for action in ("UPDATE", "DELETE"):
                    connection.execute(f"""
                        CREATE TRIGGER IF NOT EXISTS {table}_no_{action}
                        BEFORE {action} ON {table}
                        BEGIN SELECT RAISE(ABORT, 'append-only record'); END
                    """)

    def _connect(self):
        connection = sqlite3.connect(self.database)
        connection.row_factory = sqlite3.Row
        connection.execute("PRAGMA foreign_keys = ON")
        return connection

    def record_prediction(self, *, flow_key, config_id, model_version, label,
                          confidence, feature_hash):
        if label not in TRAFFIC_LABELS and label != "unknown":
            raise ValueError("Invalid prediction label")
        if not 0 <= confidence <= 1:
            raise ValueError("Confidence must be between zero and one")
        if not all((flow_key, config_id, model_version, feature_hash)):
            raise ValueError("Prediction provenance is required")
        if config_id == "live" and not flow_key.startswith("live-"):
            raise ValueError("Live identifiers must start with live-")
        with closing(self._connect()) as connection, connection:
            return connection.execute(
                """INSERT INTO predictions
                   (flow_key, config_id, model_version, label, confidence, feature_hash)
                   VALUES (?, ?, ?, ?, ?, ?)""",
                (flow_key, config_id, model_version, label, confidence, feature_hash),
            ).lastrowid

    def correct(self, prediction_id, *, label, corrector, scope="flow"):
        if label not in TRAFFIC_LABELS or not corrector or scope not in {"flow", "device_class"}:
            raise ValueError("Invalid correction")
        with closing(self._connect()) as connection, connection:
            correction_id = connection.execute(
                """INSERT INTO corrections (prediction_id, label, corrector, scope)
                   VALUES (?, ?, ?, ?)""", (prediction_id, label, corrector, scope)
            ).lastrowid
            connection.execute(
                "INSERT INTO correction_events (correction_id, status, actor) VALUES (?, ?, ?)",
                (correction_id, "pending", corrector),
            )
            return correction_id

    def transition(self, correction_id, *, status, actor):
        if not actor:
            raise ValueError("Actor is required")
        with closing(self._connect()) as connection, connection:
            connection.execute("BEGIN IMMEDIATE")
            current = connection.execute(
                """SELECT status FROM correction_events WHERE correction_id = ?
                   ORDER BY id DESC LIMIT 1""", (correction_id,)
            ).fetchone()
            if current is None or status not in TRANSITIONS.get(current["status"], set()):
                raise ValueError("Invalid correction transition")
            connection.execute(
                "INSERT INTO correction_events (correction_id, status, actor) VALUES (?, ?, ?)",
                (correction_id, status, actor),
            )

    def export_feedback(self, output: Path, *, dataset_version: str):
        if not dataset_version:
            raise ValueError("Dataset version is required")
        with closing(self._connect()) as connection:
            rows = connection.execute("""
                SELECT c.id AS correction_id, c.label AS corrected_label, c.scope,
                       c.corrector, p.id AS prediction_id, p.flow_key, p.config_id,
                       p.model_version, p.label AS predicted_label, p.feature_hash,
                       e.status, e.id AS event_id
                FROM corrections c JOIN predictions p ON p.id = c.prediction_id
                JOIN correction_events e ON e.id = (
                    SELECT max(id) FROM correction_events WHERE correction_id = c.id
                )
                WHERE e.status IN ('approved', 'applied') ORDER BY c.id
            """)
            feedback = [
                {"source": "correction", **dict(row)} for row in rows
                if row["config_id"] not in self.reserved_configurations
            ]
        manifest = {
            "dataset_version": dataset_version,
            "source": "correction",
            "excluded_configurations": sorted(self.reserved_configurations),
            "records": len(feedback),
        }
        with output.open("x", encoding="utf-8") as handle:
            json.dump({"manifest": manifest, "feedback": feedback}, handle, indent=2)
            handle.write("\n")
        return manifest

    def apply_override(self, correction_id, *, target, expires_at, actor):
        if not target or not actor or expires_at.utcoffset() is None:
            raise ValueError("An override requires a target, actor, and timezone-aware expiry")
        expiry = expires_at.astimezone(timezone.utc)
        if expiry <= datetime.now(timezone.utc):
            raise ValueError("Override expiry must be in the future")
        with closing(self._connect()) as connection, connection:
            connection.execute("BEGIN IMMEDIATE")
            correction = connection.execute(
                """SELECT c.scope, p.flow_key, e.status
                   FROM corrections c JOIN predictions p ON p.id = c.prediction_id
                   JOIN correction_events e ON e.correction_id = c.id
                   WHERE c.id = ? ORDER BY e.id DESC LIMIT 1""",
                (correction_id,),
            ).fetchone()
            if correction is None or correction["status"] != "approved":
                raise ValueError("An override requires an approved correction")
            if correction["scope"] == "flow" and target != correction["flow_key"]:
                raise ValueError("Flow override target must match the prediction")
            override = connection.execute(
                """INSERT INTO runtime_overrides (correction_id, target, expires_at, actor)
                   VALUES (?, ?, ?, ?)""",
                (correction_id, target, expiry.isoformat(), actor),
            ).lastrowid
            connection.execute(
                "INSERT INTO correction_events (correction_id, status, actor) VALUES (?, ?, ?)",
                (correction_id, "applied", actor),
            )
            return override

    def active_overrides(self):
        with closing(self._connect()) as connection:
            return [
                dict(row) for row in connection.execute(
                    """SELECT o.*, c.scope, c.label
                       FROM runtime_overrides o JOIN corrections c ON c.id = o.correction_id
                       WHERE o.expires_at > ? ORDER BY o.id""",
                    (datetime.now(timezone.utc).isoformat(),),
                )
            ]
