from __future__ import annotations

import copy
import logging
import os
import random
import subprocess
import threading
import time
from datetime import datetime

from . import youtube
from .effects import KNOB_EFFECTS, EffectEngine
from .store import DEFAULT_STATE
from .util import TubeError

log = logging.getLogger("tube.controller")


class Controller:
    """Owns "what is on screen": current clip, advancing, sleep state, effects, YouTube fetching."""

    def __init__(self, cfg, store, library, player):
        self.cfg = cfg
        self.store = store
        self.library = library
        self.player = player
        self.lock = threading.RLock()
        self.asleep = False
        self.loading_id = None
        self.error = None
        self.display_error = None
        self._gen = 0              # bumped whenever the picture is about to change
        self._playing_gen = -1     # the generation that's actually on screen
        self._timer = None         # load timer
        self._limit_timer = None   # max-play-time timer
        self._force_loop = False   # nothing is selected: keep the current clip looping
        self._dl_lock = threading.Lock()
        self._last_played = None   # clip id last sent to the player; None after a wake (no static then)
        self.effects = EffectEngine(store, lambda: (self.asleep, self.store.state()["current_id"]),
                                    self._apply_effect)
        player.on_end = self._on_end
        player.on_start = self._on_video_start
        library.on_ready = self.on_clip_ready
        library.on_before_remove = self.handle_removal

    # ---- lifecycle -----------------------------------------------------
    def start(self):
        self._configure_screen()
        self.effects.start()
        threading.Thread(target=self._clock_loop, daemon=True, name="vcr-clock").start()
        playable = self._playable_ids()
        cur = self.store.state()["current_id"]
        if cur not in playable:
            elig = self._eligible_ids()
            cur = (elig or playable or [None])[0]
            self.store.set_state(current_id=cur)
        if cur:
            self._schedule(0)

    def _apply_effect(self, effect_id):
        self.player.set_effect(effect_id)

    # ---- old-TV touches and picture fit (screen.* settings) -------------
    def _configure_screen(self):
        try:
            self.player.configure_screen(self.cfg["screen"])
        except Exception as e:
            log.warning("couldn't configure the screen: %s", e)

    def on_settings_changed(self, keys):
        if any(k.startswith("screen.") for k in keys):
            self._configure_screen()

    def preview_fit(self, fit: dict):
        """Shows unsaved picture-fit values on the TV (Settings sliders)."""
        from .player import FIT_KEYS
        saved = {k: self.cfg["screen"][k] for k in FIT_KEYS}
        self.player.preview_fit({**saved, **fit})

    CLOCK_EVERY_S = 300
    CLOCK_SHOW_S = 10

    def _clock_loop(self):
        """Wakes on every five-minute mark of the wall clock and shows the time."""
        while True:
            time.sleep(self.CLOCK_EVERY_S - time.time() % self.CLOCK_EVERY_S + 0.2)
            self.clock_tick(datetime.now())

    def clock_tick(self, now) -> str | None:
        """Shows the VCR clock if it's wanted and something is on screen; returns the text shown."""
        if not self.cfg["screen"]["clock"] or self.asleep or self._playing_gen != self._gen or now.year < 2025:
            return None  # off, screen asleep, nothing playing, or the clock hasn't synced yet
        text = f"{now.hour % 12 or 12}:{now.minute:02d} {'AM' if now.hour < 12 else 'PM'}"
        try:
            self.player.show_clock(text, self.CLOCK_SHOW_S)
        except Exception as e:
            log.warning("couldn't show the clock: %s", e)
            return None
        return text

    def _channel(self, static_ms, label=None):
        try:
            self.player.channel_change(static_ms, label)
        except Exception as e:
            log.warning("channel change effect failed: %s", e)

    def _playable_ids(self):
        return [c["id"] for c in self.store.clips() if self.library.is_playable(c)]

    def _eligible_ids(self):
        """Playable and ticked: the clips auto-advance is allowed to choose."""
        return [c["id"] for c in self.store.clips()
                if self.library.is_playable(c) and c.get("selected", True)]

    # ---- choosing the next clip ----------------------------------------
    def _next_sequential(self, cur, exclude=None):
        ids = [c["id"] for c in self.store.clips()]
        elig = {i for i in self._eligible_ids() if i != exclude}
        if not elig:
            return None
        start = ids.index(cur) + 1 if cur in ids else 0
        for k in range(len(ids)):
            cid = ids[(start + k) % len(ids)]
            if cid in elig:
                return cid  # may be `cur` itself when it's the only one ticked
        return None

    def _next_random(self, cur, exclude=None):
        elig = [i for i in self._eligible_ids() if i != exclude]
        others = [i for i in elig if i != cur]
        if others:
            return random.choice(others)  # never the same clip twice in a row
        return cur if cur in elig else None

    def advance(self, manual: bool = False):
        with self.lock:
            st = self.store.state()
            cur = st["current_id"]
            mode = st["playback"]["mode"]
            nxt = self._next_random(cur) if mode == "random" else self._next_sequential(cur)
            if nxt is None:
                if cur:  # nothing ticked: keep what's on screen looping rather than going black
                    self._force_loop = True
                    self._schedule(0)
                return
            self._set_current(nxt)

    def skip(self):
        if self.asleep:
            self.wake()
            return
        self.advance(manual=True)

    def play_clip(self, clip_id: str):
        clip = self.store.get(clip_id)
        if not clip or not self.library.is_playable(clip):
            raise TubeError("not_playable", "That clip isn't ready to play.", 409)
        if self.asleep:
            self.wake()
        with self.lock:
            self._set_current(clip_id)

    def _set_current(self, clip_id):
        self.store.set_state(current_id=clip_id)
        self.error = None
        self._force_loop = False
        self.effects.kick()
        self._schedule(0)

    def _schedule(self, delay: float):
        with self.lock:
            self._gen += 1
            gen = self._gen
            for t in (self._timer, self._limit_timer):
                if t:
                    t.cancel()
            self._limit_timer = None
            self._timer = threading.Timer(delay, self._load, args=(gen,))
            self._timer.daemon = True
            self._timer.start()

    # ---- playback rules ------------------------------------------------
    def _limits(self):
        """(extra loops or None for forever, max seconds or None) for what's about to play."""
        pb = self.store.state()["playback"]
        if pb["mode"] == "one" or self._force_loop:
            return None, None
        return int(pb["loops"]), pb["max_seconds"]

    def _arm_timer(self, gen, max_seconds):
        if self._limit_timer:
            self._limit_timer.cancel()
            self._limit_timer = None
        if max_seconds:
            self._limit_timer = threading.Timer(max_seconds, self._on_time, args=(gen,))
            self._limit_timer.daemon = True
            self._limit_timer.start()

    def _on_time(self, gen):
        with self.lock:
            if gen != self._gen or self.asleep:
                return
            if self.store.state()["playback"]["mode"] == "one" or self._force_loop:
                return
        self.advance()

    def _on_video_start(self):
        """The clip's picture is up (after the static and loading): its play time counts from now,
        so short time limits (down to 1 s) aren't eaten by the channel change."""
        with self.lock:
            if self.asleep or self._playing_gen != self._gen:
                return
            _, max_seconds = self._limits()
            self._arm_timer(self._gen, max_seconds)

    def _on_end(self, reason):
        """The player reports the clip finished its last loop (or couldn't be played)."""
        with self.lock:
            if self.asleep or self._playing_gen != self._gen:
                return
            gen = self._gen
            looping_forever = self.store.state()["playback"]["mode"] == "one" or self._force_loop
        if reason == "error":
            cur = self.store.get(self.store.state()["current_id"] or "")
            fixing = bool(cur) and self.library.reconvert(cur["id"])
            with self.lock:
                self.error = {"clip_id": cur["id"] if cur else None,
                              "message": "This clip didn't play as copied, so it's being converted now."
                              if fixing else "This clip couldn't be decoded. Skipping it."}
            if len(self._eligible_ids()) > 1:
                t = threading.Timer(2.0, lambda: self._gen == gen and self.advance())
                t.daemon = True
                t.start()
            return
        if not looping_forever:
            self.advance()

    def set_playback(self, patch: dict) -> dict:
        cur = self.store.state()["playback"]
        new = dict(cur)
        if "mode" in patch:
            if patch["mode"] not in ("sequential", "random", "one"):
                raise TubeError("bad_settings", 'Mode must be "sequential", "random" or "one".')
            new["mode"] = patch["mode"]
        if "loops" in patch:
            v = patch["loops"]
            if isinstance(v, bool) or not isinstance(v, (int, float)) or v != int(v) or not 0 <= v <= 100000:
                raise TubeError("bad_settings", "Loops must be a whole number from 0 to 100000.")
            new["loops"] = int(v)
        if "max_seconds" in patch:
            v = patch["max_seconds"]
            if v is not None:
                if isinstance(v, bool) or not isinstance(v, (int, float)) or not 1 <= v <= 86400:
                    raise TubeError("bad_settings", "Max play time must be between 1 second and 24 hours.")
                v = int(round(v))
            new["max_seconds"] = v
        if (new["mode"] == "random" and cur["mode"] != "random" and "loops" not in patch
                and "max_seconds" not in patch and cur["loops"] == 0 and cur["max_seconds"] is None):
            new["loops"], new["max_seconds"] = 20, 60  # Random's starting values
        if new["mode"] == "random" and new["max_seconds"] is None:
            raise TubeError("bad_settings", "Random mode needs a maximum play time.")
        self.store.set_state(playback=new)
        self._force_loop = False
        self._apply_playback()
        return new

    def on_selection_changed(self):
        """Ticking clips again ends the "nothing selected, keep looping" state."""
        with self.lock:
            if self._force_loop and self._eligible_ids():
                self._force_loop = False
        self._apply_playback()

    def _apply_playback(self):
        with self.lock:
            if self.asleep or self._playing_gen != self._gen:
                return
            loops, max_seconds = self._limits()
            try:
                self.player.set_loops(loops)
            except Exception as e:
                log.warning("couldn't update loops: %s", e)
            self._arm_timer(self._gen, max_seconds)

    # ---- loading -------------------------------------------------------
    def _load(self, gen: int):
        with self.lock:
            if gen != self._gen or self.asleep:
                return
            clip = self.store.get(self.store.state()["current_id"] or "")
        if not clip or not self.library.is_playable(clip):
            return
        if clip["type"] == "youtube":
            path = self.library.cached_path(clip["yt_id"])
            if path:
                os.utime(path, None)
                self._play(clip, path, gen)
            else:
                with self.lock:
                    self.loading_id = clip["id"]
                threading.Thread(target=self._fetch_and_play, args=(clip, gen), daemon=True).start()
        else:
            self._play(clip, self.library.clip_path(clip), gen)

    def _play(self, clip, path, gen):
        with self.lock:
            if gen != self._gen or self.asleep:
                return
            loops, max_seconds = self._limits()
            if self._last_played not in (None, clip["id"]):
                self._channel(self.cfg["screen"]["static_ms"])  # a different clip: change channels
            self._last_played = clip["id"]
            try:
                self.player.play(path, loops)
                self.error = None
            except Exception as e:
                log.warning("play failed: %s", e)
                self.error = {"clip_id": clip["id"], "message": f"Couldn't start playback: {e}"}
                return
            self._playing_gen = gen
            self._arm_timer(gen, max_seconds)

    def _fetch_and_play(self, clip, gen):
        with self._dl_lock:
            with self.lock:
                if gen != self._gen:
                    return
            try:
                path = youtube.download(clip["yt_url"], clip["yt_id"], self.library.cache_dir(), self.cfg)
                keep = {clip["yt_id"]}
                cur = self.store.get(self.store.state()["current_id"] or "")
                if cur and cur.get("yt_id"):
                    keep.add(cur["yt_id"])
                youtube.evict(self.library.cache_dir(), self.library.cache_cap(), keep)
            except TubeError as e:
                with self.lock:
                    if gen == self._gen:
                        self.error = {"clip_id": clip["id"], "message": e.message}
                    if self.loading_id == clip["id"]:
                        self.loading_id = None
                return
        with self.lock:
            if self.loading_id == clip["id"]:
                self.loading_id = None
        self._play(clip, path, gen)

    # ---- library events ------------------------------------------------
    def on_clip_ready(self, clip):
        with self.lock:
            others = [i for i in self._playable_ids() if i != clip["id"]]
            if self.store.state()["current_id"] not in others:
                self._set_current(clip["id"])

    def handle_removal(self, clip_id):
        with self.lock:
            if self.store.state()["current_id"] != clip_id:
                return
            nxt = self._next_sequential(clip_id, exclude=clip_id)
            if nxt is None:
                others = [i for i in self._playable_ids() if i != clip_id]
                nxt = others[0] if others else None
            if nxt:
                self._set_current(nxt)
            else:
                self.store.set_state(current_id=None)
                self._gen += 1
                for t in (self._timer, self._limit_timer):
                    if t:
                        t.cancel()
                try:
                    self.player.stop()
                except Exception as e:
                    log.warning("stop failed: %s", e)

    # ---- knob + effects --------------------------------------------------
    def knob_step(self, delta: int):
        """The knob only drives effects. While the screen sleeps, the first turn just wakes it."""
        if self.asleep:
            self.wake()
            return
        sc = self.cfg["screen"]
        pos = (self.store.state()["knob_pos"] + delta) % len(KNOB_EFFECTS)
        if sc["knob_static"] or sc["channel_label"]:
            self._channel((sc["static_ms"] or 300) if sc["knob_static"] else 0,
                          f"CH {pos + 1:02d}" if sc["channel_label"] else None)
        self.effects.knob_step(delta)

    # ---- power ---------------------------------------------------------
    def _display(self, key):
        cmd = self.cfg["display"].get(key)
        if not cmd:
            return
        try:
            r = subprocess.run(cmd, shell=True, capture_output=True, text=True, timeout=20)
            self.display_error = None if r.returncode == 0 else f"{key} failed: {(r.stderr or '').strip()[:200]}"
        except Exception as e:
            self.display_error = f"{key} failed: {e}"

    def sleep(self):
        with self.lock:
            if self.asleep:
                return
            self.asleep = True
            self._gen += 1
            for t in (self._timer, self._limit_timer):
                if t:
                    t.cancel()
        try:
            self.player.set_power(False)  # tube-render animates the switch-off, then cuts the signal
        except Exception as e:
            log.warning("switching the screen off failed: %s", e)
        self._display("off_command")
        self.effects.kick()

    def wake(self):
        with self.lock:
            if not self.asleep:
                return
            self.asleep = False
            self._last_played = None
            self._reset_modes()
        self._display("on_command")
        try:
            self.player.set_power(True)
        except Exception as e:
            log.warning("switching the screen on failed: %s", e)
        self.effects.kick(reroll=True)
        self._schedule(float(self.cfg["screen"]["wake_delay_s"]))

    def _reset_modes(self):
        """Every switch-on starts fresh: clips and effects go back to their default modes and timings
        (Sequential clips with no limits; Random effects every 2-20 s). The chosen effect, the knob
        position, clips and settings are kept."""
        d = DEFAULT_STATE
        eff = dict(self.store.state()["effect"], mode=d["effect"]["mode"])
        self.store.set_state(playback=copy.deepcopy(d["playback"]), randomizer=copy.deepcopy(d["randomizer"]),
                             effect=eff)
        self._force_loop = False

    # ---- status --------------------------------------------------------
    def status(self) -> dict:
        st = self.store.state()
        return {"asleep": self.asleep, "current_id": st["current_id"], "loading_id": self.loading_id,
                "error": self.error, "display_error": self.display_error,
                "player_alive": self.player.alive(), "playback": st["playback"],
                "effects": self.effects.settings()}
