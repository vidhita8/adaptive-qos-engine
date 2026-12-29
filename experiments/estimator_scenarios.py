"""Frozen scenario access for the estimator harness."""

import hashlib
import json
from datetime import datetime, timezone
from pathlib import Path

import yaml


class ScenarioStore:
    def __init__(self, root: Path, access_log: Path):
        self.root = root
        self.access_log = access_log
        raw = (root / "scenario-splits.json").read_bytes()
        self.manifest_hash = hashlib.sha256(raw).hexdigest()
        self.allocation = json.loads(raw)

    def load(self, name: str, *, phase: str, run_id: str):
        allowed = {"tuning": "dev", "held_out": "held_out", "confirmation": "reserved"}
        if phase not in allowed or not run_id:
            raise ValueError("Recognized phase and run ID are required")
        split = next((key for key in allowed.values() if name in self.allocation[key]), None)
        entry = {
            "timestamp": datetime.now(timezone.utc).isoformat(),
            "phase": phase, "split": split, "scenario": name, "run_id": run_id,
            "manifest_sha256": self.manifest_hash,
        }

        def log(status):
            self.access_log.parent.mkdir(parents=True, exist_ok=True)
            with self.access_log.open("a", encoding="utf-8") as output:
                output.write(json.dumps({**entry, "status": status}) + "\n")

        log("attempt")
        if split != allowed[phase]:
            log("denied")
            raise PermissionError(f"{name} is outside the {phase} allocation")
        payload = (self.root / f"{name}.yaml").read_bytes()
        digest = hashlib.sha256(payload).hexdigest()
        entry["scenario_sha256"] = digest
        if digest != self.allocation[split][name]:
            log("hash_mismatch")
            raise ValueError("Scenario differs from frozen allocation")
        data = yaml.safe_load(payload)
        if data["name"] != name or data["split"] != split:
            log("metadata_mismatch")
            raise ValueError("Scenario metadata differs from allocation")
        log("loaded")
        return data
