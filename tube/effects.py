from __future__ import annotations

import logging
import math
import os
import random
import threading
import time

from .player import PlayerTimeout
from .util import TubeError

log = logging.getLogger("tube.effects")
SHADER_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), "shaders")

# (id, name, cost, description). Effects run live as GPU shaders; "medium" ones do more per-pixel
# work (noise, several steps of colour math) and are the first to check if playback stutters.
CATALOG = [
    ("none", "None", "light", "No effect."),
    ("vintage", "Vintage", "medium", "Faded sepia with grain and darkened corners."),
    ("bw", "Black & white", "light", "Drops all colour."),
    ("sepia", "Sepia", "light", "Warm brown monochrome."),
    ("colorshift", "Color shift", "light", "Hues slowly rotate around the colour wheel."),
    ("invert", "Invert", "light", "Negative image."),
    ("posterize", "Posterize", "light", "Reduces each colour channel to a few flat levels."),
    ("pixelate", "Pixelate", "light", "Chunky 8-pixel blocks."),
    ("scanlines", "CRT scanlines", "light", "Dark horizontal lines like an old tube TV."),
    ("grain", "Film grain", "medium", "Animated noise."),
    ("vignette", "Vignette", "light", "Darkened corners."),
    ("mirror", "Mirror", "light", "Flipped left to right."),
    ("flip", "Flip", "light", "Upside down."),
    ("rotate180", "Rotate 180°", "light", "Upside down and mirrored."),
    ("bright", "Bright", "light", "Lifts brightness."),
    ("contrast", "High contrast", "light", "Punchier darks and lights."),
    ("vivid", "Vivid", "light", "Boosts colour saturation."),
    # Added with tube-render (GLES2 on the Pi's GPU). Costs measured on a Pi Zero W at 800x600:
    # "light" < 9 ms of GPU per frame, "medium" 9-13 ms, "heavy" 13-17 ms (budget 33 ms at 30 fps).
    ("kaleidoscope", "Kaleidoscope", "medium", "Eight mirrored wedges around the centre, slowly turning."),
    ("ripple", "Ripple", "light", "Water-like rings spreading out from the centre."),
    ("fisheye", "Fisheye", "light", "Lens bulge: the centre is magnified."),
    ("swirl", "Swirl", "medium", "A whirlpool at the centre that winds and unwinds."),
    ("thermal", "Thermal camera", "light", "Brightness shown as a heat-camera palette."),
    ("nightvision", "Night vision", "light", "Green, grainy image intensifier with dark edges."),
    ("gameboy", "Game Boy", "light", "Four shades of green with dithered chunky pixels."),
    ("duotone", "Duotone", "light", "Violet shadows and orange highlights."),
    ("vhs", "VHS tape", "heavy", "Wobble, smeared colour, a rolling tracking band and tape noise."),
    ("glitch", "Glitch", "medium", "Bursts of sliced rows, split colours and inverted blocks."),
    ("chromatic", "Chromatic aberration", "light", "Red and blue fringes towards the edges."),
    ("crt", "Curved CRT", "light", "Bulging glass, scanlines and RGB phosphor stripes."),
    ("trails", "Trails", "medium", "Moving things leave fading ghost copies."),
    ("neon", "Neon edges", "heavy", "Glowing rainbow outlines on black."),
    ("halftone", "Halftone", "light", "Newspaper-print dots sized by darkness."),
    ("psychedelic", "Psychedelic", "medium", "Kaleidoscope with cycling rainbow colours and a breathing zoom."),
]
IDS = [c[0] for c in CATALOG]

# The 13 positions of the knob, from subtle to wild. "None" is position 1; rotate 180 isn't on the dial.
KNOB_EFFECTS = ["none", "bw", "sepia", "vintage", "scanlines", "grain", "colorshift",
                "vivid", "invert", "posterize", "pixelate", "mirror", "flip"]
assert len(KNOB_EFFECTS) == 13 and all(e in IDS for e in KNOB_EFFECTS) and "rotate180" not in KNOB_EFFECTS


def catalog() -> list:
    return [{"id": i, "name": n, "cost": c, "description": d,
             "knob": KNOB_EFFECTS.index(i) + 1 if i in KNOB_EFFECTS else None} for i, n, c, d in CATALOG]


def _num(v, lo, hi, label):
    try:
        v = float(v)
    except (TypeError, ValueError):
        raise TubeError("bad_settings", f"{label} must be a number.")
    if not lo <= v <= hi:
        raise TubeError("bad_settings", f"{label} must be between {lo:g} and {hi:g} seconds.")
    return v


class EffectEngine:
    """Applies the chosen effect, or rolls random ones on a timer in random mode."""

    def __init__(self, store, ctx, apply):
        self.store = store
        self.ctx = ctx          # () -> (asleep, current_clip_id)
        self.apply = apply      # (shader_path | None) -> None
        self.cv = threading.Condition()
        self._applied = "<unset>"
        self._rolled = "<none>"  # sentinel: nothing rolled yet
        self._next_roll = 0.0
        self._dirty = False
        self._stop = False
        self.active = None
        self.apply_error = None   # shown in the panel when the screen can't keep up
        self.retry_after = 10.0   # seconds before retrying after a hard failure

    def start(self):
        threading.Thread(target=self._loop, daemon=True, name="effects").start()

    def kick(self, reroll: bool = False):
        with self.cv:
            if reroll:
                self._rolled = "<none>"
            self._dirty = True
            self.cv.notify_all()

    def stop(self):
        with self.cv:
            self._stop = True
            self.cv.notify_all()

    def settings(self) -> dict:
        s = self.store.state()
        return {"mode": s["effect"]["mode"], "effect_id": s["effect"]["effect_id"],
                "randomizer": s["randomizer"], "knob_pos": s["knob_pos"], "active": self.active,
                "apply_error": self.apply_error}

    def update(self, patch: dict):
        s = self.store.state()
        eff = dict(s["effect"])
        rnd = {"duration": dict(s["randomizer"]["duration"])}
        pos = s["knob_pos"]
        if "mode" in patch:
            if patch["mode"] not in ("fixed", "sequential", "random"):
                raise TubeError("bad_settings", 'Mode must be "fixed" (One), "sequential" or "random".')
            eff["mode"] = patch["mode"]
        if "effect_id" in patch:
            if patch["effect_id"] not in IDS:
                raise TubeError("bad_settings", "Unknown effect.")
            eff["effect_id"] = patch["effect_id"]
            if patch["effect_id"] in KNOB_EFFECTS:
                pos = KNOB_EFFECTS.index(patch["effect_id"])  # the knob continues from here
        d = (patch.get("randomizer") or {}).get("duration")
        if d:
            if d.get("mode") not in ("fixed", "range"):
                raise TubeError("bad_settings", "Duration mode must be fixed or range.")
            nd = rnd["duration"]
            nd["mode"] = d["mode"]
            if "fixed" in d:
                nd["fixed"] = _num(d["fixed"], 1, 3600, "Fixed duration")
            if "min" in d:
                nd["min"] = _num(d["min"], 1, 3600, "Minimum duration")
            if "max" in d:
                nd["max"] = _num(d["max"], 1, 3600, "Maximum duration")
            if nd["min"] > nd["max"]:
                raise TubeError("bad_settings", "Minimum duration can't be longer than the maximum.")
        self.store.set_state(effect=eff, randomizer=rnd, knob_pos=pos)
        self.kick(reroll=True)

    def knob_step(self, delta: int):
        """One notch: move along the 13-position dial and show that effect (leaves Random mode)."""
        pos = (self.store.state()["knob_pos"] + delta) % len(KNOB_EFFECTS)
        self.store.set_state(knob_pos=pos, effect={"mode": "fixed", "effect_id": KNOB_EFFECTS[pos]})
        self.active = KNOB_EFFECTS[pos]
        self.kick(reroll=True)

    def _decide(self):
        """Returns (effect_id, seconds_to_wait | None, new_dwell | None). Called with cv held."""
        asleep, current = self.ctx()
        if asleep or current is None:
            return "none", None, None
        s = self.store.state()
        eff = s["effect"]
        if eff["mode"] == "fixed":
            return eff["effect_id"], None, None
        now = time.monotonic()
        if self._rolled != "<none>" and now < self._next_roll:
            return self._rolled, (None if self._next_roll == math.inf else self._next_roll - now), None
        d = s["randomizer"]["duration"]
        dur = d["fixed"] if d["mode"] == "fixed" else random.uniform(d["min"], d["max"])
        if eff["mode"] == "sequential":
            # The next effect in list order, starting after the one on screen (or the chosen one).
            cur = self._rolled if self._rolled in IDS else (self.active if self.active in IDS else eff["effect_id"])
            self._rolled = IDS[(IDS.index(cur) + 1) % len(IDS)] if cur in IDS else IDS[0]
        else:
            # Uniform pick over every effect (None included); repeats are allowed.
            self._rolled = random.choice(IDS)
        self._next_roll = math.inf  # the dwell starts once the screen has actually switched
        return self._rolled, None, dur

    def _loop(self):
        while True:
            with self.cv:
                if self._stop:
                    return
                self._dirty = False  # anything that changes after this point re-runs the loop
                effect, wait, dwell = self._decide()
            if effect != self._applied:
                t0 = time.monotonic()
                try:
                    self.apply(os.path.join(SHADER_DIR, effect + ".glsl") if effect != "none" else None)
                    self._applied = effect
                    self.apply_error = None
                except PlayerTimeout:
                    # mpv accepted the change and is still busy; sending it again would only queue more work.
                    self._applied = effect
                    took = time.monotonic() - t0
                    self.apply_error = (f"The screen took over {took:.0f} s to switch effects. "
                                        "The Pi may be too busy (conversion, download) or the effect too heavy.")
                    log.warning("effect %s: %s", effect, self.apply_error)
                except Exception as e:
                    log.warning("couldn't apply effect %s: %s", effect, e)
                    self._applied = "<unset>"
                    self.apply_error = f"Couldn't switch the effect: {e}"
                    wait = self.retry_after
            self.active = effect
            with self.cv:
                if dwell is not None:  # random mode: time the effect from when it's on screen
                    self._next_roll = time.monotonic() + dwell
                    wait = dwell
                if self._stop:
                    return
                if not self._dirty:
                    self.cv.wait(timeout=wait if wait is not None else 3600)
