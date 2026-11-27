from __future__ import annotations

import logging
import threading
from collections import deque

from .util import new_id

log = logging.getLogger("tube.jobs")


class Job:
    def __init__(self, clip_id: str, src: str, reservation):
        self.id = new_id()
        self.clip_id = clip_id
        self.src = src
        self.reservation = reservation
        self.state = "waiting"  # waiting | running
        self.progress = 0.0
        self.copy = None  # True once it's known the file only needs copying, False if it's converted
        self.no_copy = False  # always convert (a copied clip that wouldn't play)
        self.cancel = threading.Event()

    def public(self) -> dict:
        return {"id": self.id, "clip_id": self.clip_id, "state": self.state,
                "progress": round(self.progress, 3), "copy": self.copy}


class JobQueue:
    """Runs one conversion at a time (to keep storage and CPU pressure low)."""

    def __init__(self, runner, on_cancel_waiting):
        self._runner = runner
        self._on_cancel = on_cancel_waiting
        self._cv = threading.Condition()
        self._waiting: deque = deque()
        self._running: Job | None = None
        threading.Thread(target=self._loop, daemon=True, name="jobs").start()

    def submit(self, job: Job):
        with self._cv:
            self._waiting.append(job)
            self._cv.notify()

    def active(self) -> list:
        with self._cv:
            jobs = ([self._running] if self._running else []) + list(self._waiting)
            return [j.public() for j in jobs]

    def cancel_clip(self, clip_id: str) -> bool:
        with self._cv:
            if self._running and self._running.clip_id == clip_id:
                self._running.cancel.set()
                return True
            for j in list(self._waiting):
                if j.clip_id == clip_id:
                    self._waiting.remove(j)
                    break
            else:
                return False
        self._on_cancel(j)
        return True

    def cancel_all(self) -> int:
        with self._cv:
            waiting = list(self._waiting)
            self._waiting.clear()
            if self._running:
                self._running.cancel.set()
        for j in waiting:
            self._on_cancel(j)
        return len(waiting) + (1 if self._running else 0)

    def _loop(self):
        while True:
            with self._cv:
                while not self._waiting:
                    self._cv.wait()
                job = self._waiting.popleft()
                job.state = "running"
                self._running = job
            try:
                self._runner(job)
            except Exception:
                log.exception("job %s crashed", job.id)
            finally:
                with self._cv:
                    self._running = None
