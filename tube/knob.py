from __future__ import annotations

import logging
import os
import struct
import threading
import time

log = logging.getLogger("tube.knob")

# struct input_event { struct timeval time; __u16 type; __u16 code; __s32 value; }
EVENT = struct.Struct("@llHHi")
EV_REL = 0x02


class Knob:
    """Reads a rotary encoder exposed as a Linux input device.

    Enable the kernel driver in /boot/firmware/config.txt, e.g.
        dtoverlay=rotary-encoder,pin_a=17,pin_b=27,relative_axis=1,steps-per-period=2
    which creates /dev/input/eventN (see README for a stable by-path name).
    """

    def __init__(self, cfg: dict, on_step):
        self.cfg = cfg
        self.device = cfg["knob"]["device"]
        self.on_step = on_step
        self._acc = 0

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
                        _, _, etype, _, value = EVENT.unpack(data)
                        if etype == EV_REL and value:
                            self._handle(value)
            except OSError as e:
                log.warning("knob device unavailable (%s); retrying", e)
            time.sleep(3)

    def _handle(self, value: int):
        k = self.cfg["knob"]  # read live so Settings changes apply without a restart
        per_notch = max(1, int(k.get("events_per_notch", 1)))
        self._acc += -value if k.get("invert") else value
        while abs(self._acc) >= per_notch:
            step = 1 if self._acc > 0 else -1
            self._acc -= step * per_notch
            self.on_step(step)
