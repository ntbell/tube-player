from __future__ import annotations

import logging
import struct
import threading
import time

log = logging.getLogger("tube.knob")

# struct input_event { struct timeval time; __u16 type; __u16 code; __s32 value; }
EVENT = struct.Struct("@llHHi")
EV_REL = 0x02


class Knob:
    """Reads a rotary encoder through the kernel's rotary-encoder driver (see docs/setup.md).

    One click arrives as a burst of steps (contact bounce, or gearing). A burst is one click: it
    counts once `events_per_notch` of its steps agree on a direction, and ends after `debounce_ms`
    of stillness, timed by the kernel's event timestamps.
    """

    def __init__(self, cfg: dict, on_step, clock=time.monotonic):
        self.cfg = cfg
        self.device = cfg["knob"]["device"]
        self.on_step = on_step
        self._clock = clock
        self._quiet_until = float("-inf")
        self._votes = {1: 0, -1: 0}
        self._done = False

    def start(self):
        threading.Thread(target=self._run, daemon=True, name="knob").start()

    def _run(self):
        while True:
            try:
                with open(self.device, "rb", buffering=0) as f:
                    log.info("reading knob from %s", self.device)
                    while True:
                        data = f.read(EVENT.size)
                        if len(data) < EVENT.size:
                            break
                        sec, usec, etype, _, value = EVENT.unpack(data)
                        if etype == EV_REL and value:
                            # When the knob moved, not when we read it: a channel change can
                            # take longer than the bounce window.
                            self._handle(value, sec + usec / 1e6)
            except OSError as e:
                log.warning("knob device unavailable (%s); retrying", e)
            time.sleep(3)

    def _handle(self, value: int, when: float | None = None):
        """`when` is the event's own time (seconds); without it, the time it's handled."""
        k = self.cfg["knob"]  # read live so Settings changes apply without a restart
        now = self._clock() if when is None else when
        quiet = max(0, int(k.get("debounce_ms", 80))) / 1000
        if now >= self._quiet_until:  # still long enough: a new click
            self._votes = {1: 0, -1: 0}
            self._done = False
        self._quiet_until = now + quiet
        if self._done:
            return
        d = 1 if value > 0 else -1
        if k.get("invert"):
            d = -d
        self._votes[d] += abs(value)
        if self._votes[d] >= max(1, int(k.get("events_per_notch", 1))):
            self._done = True
            self.on_step(d)
