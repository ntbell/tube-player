from __future__ import annotations

import copy
import json
import os
import threading

DAYS = ["mon", "tue", "wed", "thu", "fri", "sat", "sun"]

DEFAULT_STATE = {
    "current_id": None,
    "effect": {"mode": "random", "effect_id": "none"},          # mode: fixed ("One") | sequential | random
    "randomizer": {"duration": {"mode": "range", "fixed": 10, "min": 2, "max": 20}},
    "playback": {"mode": "sequential", "loops": 0, "max_seconds": None},  # sequential | random | one
    "knob_pos": 0,
    "effects_off": [],  # unticked effects: Random and Sequential skip them

    # On at 8 PM every evening; off at 9 PM Monday-Thursday and at midnight on Friday-Sunday nights
    # (a sleep time earlier than the wake time means the next morning).
    "schedule": {d: {"wake": "20:00", "sleep": "21:00" if d in ("mon", "tue", "wed", "thu") else "00:00"} for d in DAYS},
}


class Store:
    def __init__(self, path: str):
        self.path = path
        self.lock = threading.RLock()
        self.data = {"clips": [], "state": copy.deepcopy(DEFAULT_STATE)}
        if os.path.exists(path):
            with open(path, "r", encoding="utf-8") as f:
                loaded = json.load(f)
            self.data["clips"] = loaded.get("clips", [])
            st = loaded.get("state", {})
            for k, v in DEFAULT_STATE.items():
                if isinstance(v, dict):
                    self.data["state"][k].update(st.get(k, {}))
                else:
                    self.data["state"][k] = st.get(k, v)
            eff = self.data["state"]["effect"]
            if eff.get("mode") not in ("fixed", "sequential", "random"):  # older "none" mode is now the None effect
                eff["mode"], eff["effect_id"] = "fixed", "none"
            self.data["state"]["randomizer"].pop("clip_ids", None)

    def _save(self):
        tmp = self.path + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(self.data, f, indent=1)
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp, self.path)

    def clips(self) -> list:
        with self.lock:
            return copy.deepcopy(self.data["clips"])

    def get(self, clip_id: str):
        with self.lock:
            for c in self.data["clips"]:
                if c["id"] == clip_id:
                    return copy.deepcopy(c)
        return None

    def add(self, clip: dict):
        with self.lock:
            self.data["clips"].append(clip)
            self._save()

    def update(self, clip_id: str, **fields) -> bool:
        with self.lock:
            for c in self.data["clips"]:
                if c["id"] == clip_id:
                    c.update(fields)
                    self._save()
                    return True
        return False

    def delete(self, clip_id: str):
        with self.lock:
            self.data["clips"] = [c for c in self.data["clips"] if c["id"] != clip_id]
            self._save()

    def select_all(self, value: bool):
        with self.lock:
            for c in self.data["clips"]:
                c["selected"] = bool(value)
            self._save()

    def reorder(self, ids: list):
        with self.lock:
            by_id = {c["id"]: c for c in self.data["clips"]}
            ordered = [by_id[i] for i in ids if i in by_id]
            rest = [c for c in self.data["clips"] if c["id"] not in set(ids)]
            self.data["clips"] = ordered + rest
            self._save()

    def state(self) -> dict:
        with self.lock:
            return copy.deepcopy(self.data["state"])

    def set_state(self, **fields):
        with self.lock:
            self.data["state"].update(fields)
            self._save()
