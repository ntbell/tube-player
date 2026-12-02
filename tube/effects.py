from __future__ import annotations

import logging
import math
import random
import threading
import time

from .util import TubeError

log = logging.getLogger("tube.effects")

# (id, name, cost, group, description), in the order the panel shows them and Sequential steps through.
# Cost = GPU time per frame on a Pi Zero W at 800x600 (budget 33 ms at 30 fps):
# "light" under 9 ms, "medium" 9-13 ms, "heavy" over 13 ms. Every effect holds 30 fps.
CATALOG = [
    ("none", "None", "light", "Off", "No effect."),
    ("crt", "Curved CRT", "light", "Retro TV", "Bulging glass, scanlines and RGB phosphor stripes."),
    ("scanlines", "CRT scanlines", "light", "Retro TV", "Dark horizontal lines like an old tube TV."),
    ("vhs", "VHS tape", "heavy", "Retro TV", "Wobble, smeared colour, a rolling tracking band and tape noise."),
    ("cctv", "Security camera", "medium", "Retro TV", "Grainy black-and-white CCTV with a rolling bar and dark edges."),
    ("signalloss", "Signal loss", "heavy", "Retro TV", "Bursts where the picture rolls, tears and breaks into static."),
    ("grain", "Film grain", "light", "Retro TV", "Animated noise."),
    ("vintage", "Vintage", "light", "Retro TV", "Faded sepia with grain and darkened corners."),
    ("vroll", "Vertical roll", "light", "Bad reception", "The picture slowly rolls upwards with a black bar, like lost vertical hold."),
    ("ghosting", "Antenna ghosting", "light", "Bad reception", "Faint offset echoes of the picture, like a bad aerial."),
    ("rfnoise", "RF interference", "medium", "Bad reception", "Drifting rainbow bars and herringbone patterns over the picture."),
    ("weaksignal", "Weak signal", "medium", "Bad reception", "Reception drifts between clean, light snow and heavy snow."),
    ("composite", "Composite bleed", "light", "Bad reception", "Colours smear sideways and crawl along edges, like a cheap video cable."),
    ("interlace", "Interlace", "medium", "Bad reception", "Alternate lines lag a frame behind, combing anything that moves."),
    ("afterglow", "Phosphor afterglow", "medium", "Bad reception", "Bright parts leave slowly fading trails, like an old tube."),
    ("breathing", "Picture breathing", "light", "Bad reception", "The picture swells and dims on bright scenes, like a tired power supply."),
    ("gameboy", "Game Boy", "light", "Retro computer", "Four shades of green with dithered chunky pixels."),
    ("cga", "CGA colours", "medium", "Retro computer", "Old PC colours (black, cyan, magenta, white), dithered."),
    ("teletext", "Teletext", "light", "Retro computer", "Chunky 8-colour block mosaic like TV text pages."),
    ("ascii", "ASCII terminal", "light", "Retro computer", "The picture redrawn as green text characters."),
    ("ledmatrix", "LED sign", "light", "Retro computer", "Glowing round LEDs on black, like a stadium sign."),
    ("lcd", "Handheld LCD", "medium", "Retro computer", "Visible RGB subpixels with ghosting, like an old handheld."),
    ("pixelate", "Pixelate", "light", "Retro computer", "Chunky 8-pixel blocks."),
    ("posterize", "Posterize", "light", "Retro computer", "Reduces each colour channel to a few flat levels."),
    ("glitch", "Glitch", "medium", "Glitch & motion", "Bursts of sliced rows, split colours and inverted blocks."),
    ("datamosh", "Datamosh", "heavy", "Glitch & motion", "Blocks smear and drag like broken video compression."),
    ("trails", "Trails", "medium", "Glitch & motion", "Moving things leave fading ghost copies."),
    ("motionheat", "Motion heat", "medium", "Glitch & motion", "Only moving things glow hot; still parts fade to blue."),
    ("chromatic", "Chromatic aberration", "light", "Glitch & motion", "Red and blue fringes towards the edges."),
    ("thermal", "Thermal camera", "light", "Vision", "Brightness shown as a heat-camera palette."),
    ("nightvision", "Night vision", "light", "Vision", "Green, grainy image intensifier with dark edges."),
    ("infrared", "Infrared film", "light", "Vision", "False colour: greens turn pink-red, blues go dark."),
    ("neon", "Neon edges", "heavy", "Vision", "Glowing rainbow outlines on black."),
    ("oscilloscope", "Oscilloscope", "heavy", "Vision", "Green phosphor outlines that glow and linger."),
    ("hologram", "Hologram", "medium", "Vision", "See-through cyan projection with scan bars and flicker."),
    ("halftone", "Halftone", "light", "Colour & print", "Newspaper-print dots sized by darkness."),
    ("duotone", "Duotone", "light", "Colour & print", "Violet shadows and orange highlights."),
    ("bw", "Black & white", "light", "Colour & print", "Drops all colour."),
    ("sepia", "Sepia", "light", "Colour & print", "Warm brown monochrome."),
    ("colorshift", "Color shift", "light", "Colour & print", "Hues slowly rotate around the colour wheel."),
    ("invert", "Invert", "light", "Colour & print", "Negative image."),
    ("contrast", "High contrast", "light", "Colour & print", "Punchier darks and lights."),
    ("vivid", "Vivid", "light", "Colour & print", "Boosts colour saturation."),
    ("bright", "Bright", "light", "Colour & print", "Lifts brightness."),
    ("vignette", "Vignette", "light", "Colour & print", "Darkened corners."),
    ("kaleidoscope", "Kaleidoscope", "medium", "Warp", "Eight mirrored wedges around the centre, slowly turning."),
    ("psychedelic", "Psychedelic", "medium", "Warp", "Kaleidoscope with cycling rainbow colours and a breathing zoom."),
    ("swirl", "Swirl", "medium", "Warp", "A whirlpool at the centre that winds and unwinds."),
    ("ripple", "Ripple", "light", "Warp", "Water-like rings spreading out from the centre."),
    ("fisheye", "Fisheye", "light", "Warp", "Lens bulge: the centre is magnified."),
    ("mirror", "Mirror", "light", "Flip", "Flipped left to right."),
    ("flip", "Flip", "light", "Flip", "Upside down."),
    ("rotate180", "Rotate 180°", "light", "Flip", "Upside down and mirrored."),
]
IDS = [c[0] for c in CATALOG]
NAMES = {c[0]: c[1] for c in CATALOG}

# The knob's default positions (config: knob.effects): None and Curved CRT first, then the most
# interesting composite effects.
DEFAULT_KNOB_EFFECTS = ["none", "crt", "glitch", "trails", "neon", "gameboy", "thermal", "nightvision",
                        "scanlines", "posterize", "vhs", "ascii", "datamosh"]
assert all(e in IDS for e in DEFAULT_KNOB_EFFECTS)


def knob_effects(cfg: dict) -> list:
    """The knob's positions from the config: known effects only, else the default."""
    return [e for e in cfg["knob"].get("effects") or [] if e in NAMES] or DEFAULT_KNOB_EFFECTS


def catalog(dial: list) -> list:
    return [{"id": i, "name": n, "cost": c, "group": g, "description": d,
             "knob": dial.index(i) + 1 if i in dial else None} for i, n, c, g, d in CATALOG]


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

    def __init__(self, store, ctx, apply, dial=lambda: DEFAULT_KNOB_EFFECTS):
        self.store = store
        self.ctx = ctx          # () -> (asleep, current_clip_id)
        self.apply = apply      # (effect_id) -> None
        self.dial = dial        # () -> the knob's positions (effect ids)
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
                "randomizer": s["randomizer"], "knob_pos": s["knob_pos"], "off": s["effects_off"],
                "active": self.active, "apply_error": self.apply_error}

    def update(self, patch: dict):
        s = self.store.state()
        eff = dict(s["effect"])
        rnd = {"duration": dict(s["randomizer"]["duration"])}
        pos = s["knob_pos"]
        off = s["effects_off"]
        if "off" in patch:
            if not isinstance(patch["off"], list) or not set(patch["off"]) <= set(IDS):
                raise TubeError("bad_settings", "off must be a list of effect ids.")
            off = [i for i in IDS if i in patch["off"]]
        if "mode" in patch:
            if patch["mode"] not in ("fixed", "sequential", "random"):
                raise TubeError("bad_settings", 'Mode must be "fixed" (One), "sequential" or "random".')
            eff["mode"] = patch["mode"]
        if "effect_id" in patch:
            if patch["effect_id"] not in IDS:
                raise TubeError("bad_settings", "Unknown effect.")
            eff["effect_id"] = patch["effect_id"]
            if patch["effect_id"] in self.dial():
                pos = self.dial().index(patch["effect_id"])  # the knob continues from here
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
        self.store.set_state(effect=eff, randomizer=rnd, knob_pos=pos, effects_off=off)
        self.kick(reroll=True)

    def knob_step(self, delta: int) -> str:
        """One notch along the dial: shows that effect (leaving Random mode) and returns it."""
        dial = self.dial()
        pos = (self.store.state()["knob_pos"] + delta) % len(dial)
        self.store.set_state(knob_pos=pos, effect={"mode": "fixed", "effect_id": dial[pos]})
        self.active = dial[pos]
        self.kick(reroll=True)
        return dial[pos]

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
        pool = [i for i in IDS if i not in s["effects_off"]] or ["none"]  # the ticked effects
        if eff["mode"] == "sequential":
            # The next ticked effect in list order, after the one on screen (or the chosen one).
            cur = self._rolled if self._rolled in IDS else (self.active if self.active in IDS else eff["effect_id"])
            start = IDS.index(cur) + 1 if cur in IDS else 0
            self._rolled = next(i for i in IDS[start:] + IDS[:start] if i in pool)
        else:
            self._rolled = random.choice(pool)  # uniform; repeats allowed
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
                try:
                    self.apply(effect)
                    self._applied = effect
                    self.apply_error = None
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
