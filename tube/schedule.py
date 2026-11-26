from __future__ import annotations

import logging
import re
import subprocess
import threading
import time
from datetime import datetime, timedelta

from .store import DAYS
from .util import TubeError

log = logging.getLogger("tube.schedule")
TIME_RE = re.compile(r"^([01]\d|2[0-3]):[0-5]\d$")


def clock_synced() -> bool:
    """A Pi has no battery clock, so don't act on the schedule until NTP has set the time."""
    try:
        r = subprocess.run(["timedatectl", "show", "-p", "NTPSynchronized", "--value"],
                           capture_output=True, text=True, timeout=5)
        if r.returncode == 0 and r.stdout.strip() in ("yes", "no"):
            return r.stdout.strip() == "yes"
    except Exception:
        pass
    return True  # no timedatectl (e.g. a desktop): trust the clock


class Scheduler:
    """Per-day wake and sleep times. Manual sleep/wake sticks until the next scheduled event."""

    def __init__(self, store, controller, now=datetime.now, synced=clock_synced):
        self.store = store
        self.controller = controller
        self.now = now
        self.synced = synced
        self._last: datetime | None = None
        self._lock = threading.Lock()

    # ---- settings ------------------------------------------------------
    def get(self) -> dict:
        return self.store.state()["schedule"]

    def update(self, patch: dict) -> dict:
        sched = {d: dict(v) for d, v in self.get().items()}

        def apply(day_keys, values):
            for d in day_keys:
                for k in ("wake", "sleep"):
                    if k in values:
                        v = values[k]
                        if v in ("", None):
                            v = None
                        elif not isinstance(v, str) or not TIME_RE.match(v):
                            raise TubeError("bad_schedule", f"{k.capitalize()} time must look like 07:30 (24-hour).")
                        sched[d][k] = v

        if isinstance(patch.get("all"), dict):
            apply(DAYS, patch["all"])
        for d, values in (patch.get("days") or {}).items():
            if d not in DAYS or not isinstance(values, dict):
                raise TubeError("bad_schedule", f"Unknown day: {d}.")
            apply([d], values)
        for d, v in sched.items():
            if v["wake"] and v["wake"] == v["sleep"]:
                raise TubeError("bad_schedule", f"On {d.upper()}, wake and sleep can't be the same time.")
        self.store.set_state(schedule=sched)
        return sched

    def clock_info(self) -> dict:
        n = self.now().astimezone()
        off = n.utcoffset() or timedelta(0)
        mins = int(off.total_seconds() // 60)
        sign = "+" if mins >= 0 else "-"
        return {"now": n.strftime("%a %H:%M"), "timezone": f"{n.tzname()} (UTC{sign}{abs(mins) // 60:02d}:{abs(mins) % 60:02d})",
                "synced": self.synced()}

    # ---- evaluation ----------------------------------------------------
    def _events_on(self, day) -> list:
        """A day's events. A sleep time earlier than that day's wake time is the next morning,
        so "wake 20:00, sleep 00:00" on Friday means Friday night until midnight."""
        entry = self.get()[DAYS[day.weekday()]]
        out = []
        for action in ("wake", "sleep"):  # sleep last, so it wins a tie
            t = entry.get(action)
            if t:
                h, m = map(int, t.split(":"))
                at = datetime(day.year, day.month, day.day, h, m)
                if action == "sleep" and entry.get("wake") and t < entry["wake"]:
                    at += timedelta(days=1)
                out.append((at, action))
        return out

    def _latest_between(self, start: datetime | None, end: datetime):
        """Latest event in (start, end]; with start=None, the latest event in the past week."""
        lo = start or end - timedelta(days=8)
        found = []
        day = lo.date() - timedelta(days=1)  # the day before can own an overnight sleep
        while day <= end.date():
            found += [e for e in self._events_on(day) if lo < e[0] <= end]
            day += timedelta(days=1)
        return max(found, key=lambda e: e[0], default=None)

    def tick(self):
        if not self.synced():
            return
        with self._lock:
            now = self.now().replace(tzinfo=None, microsecond=0)
            if self._last and now < self._last:
                self._last = None  # the clock jumped backwards
            ev = self._latest_between(self._last, now)
            self._last = now
        if ev:
            log.info("schedule: %s (%s)", ev[1], ev[0].strftime("%a %H:%M"))
            (self.controller.sleep if ev[1] == "sleep" else self.controller.wake)()

    def start(self):
        def loop():
            while True:
                try:
                    self.tick()
                except Exception:
                    log.exception("schedule tick failed")
                time.sleep(15)
        threading.Thread(target=loop, daemon=True, name="schedule").start()
