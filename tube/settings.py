from __future__ import annotations

import copy
import hmac

from . import config, effects
from .util import TubeError

FIT = ["stretch", "fit", "fill"]
SCALE = ["fast_bilinear", "bicubic", "bilinear", "lanczos", "neighbor", "spline"]


def S(key, label, group, kind, help="", restart=False, advanced=False, hidden=False, **kw):
    """advanced: runs commands, only editable when the config file allows it. hidden: not worth showing in the UI."""
    return dict(key=key, label=label, group=group, type=kind, help=help, restart=restart,
                advanced=advanced, hidden=hidden, **kw)


SCHEMA = [
    S("lan_only", "Only allow devices on your home network", "Network & access", "bool",
      "Blocks any request that doesn't come from your local network."),
    S("session_days", "Stay signed in for (days)", "Network & access", "int", min=1, max=365),
    S("max_devices", "Devices using the panel at once", "Network & access", "int",
      "One more is asked to wait until another closes the panel.", min=1, max=20),
    S("bind", "Listen address", "Network & access", "text",
      "0.0.0.0 listens on every network interface.", restart=True, hidden=True),
    S("port", "Port", "Network & access", "int", "The panel's address uses this port after a restart (80 means no port in the address).",
      restart=True, min=1, max=65535),
    S("storage", "Drives for clips (used in order)", "Storage", "storage",
      "New clips go on the first drive with room, keeping its reserve free. A drive with a mount point "
      "is skipped while it's unplugged.", restart=True),
    S("max_upload_gb", "Largest upload (GB)", "Storage", "float", min=0.01, max=1000),
    S("cache.max_gb", "Space for YouTube videos (GB)", "Storage", "float",
      "When it's full, the oldest videos are removed first (they download again if played). The one playing is never removed.", min=0, max=1000),
    S("cache.dir", "Folder for YouTube videos", "Storage", "text",
      "Leave blank to keep them on the first available drive.", nullable=True),
    S("transcode.fit", "Clips that aren't the screen's shape (4:3)", "Conversion", "select",
      "Stretch fills the screen (shapes may look wider). Fit adds black bars. Fill crops the edges. Applies to clips converted from now on.",
      choices=FIT),
    S("transcode.width", "Screen width (px)", "Conversion", "int", "Applies to clips converted from now on.",
      min=160, max=1920),
    S("transcode.height", "Screen height (px)", "Conversion", "int", "Applies to clips converted from now on.",
      min=120, max=1080),
    S("transcode.scale_flags", "Scaling quality", "Conversion", "select",
      "fast_bilinear converts fastest on the Pi. bicubic and lanczos are a little sharper but take about twice as long. neighbor keeps pixel art crisp.", choices=SCALE),
    S("transcode.fps_max", "Highest frame rate (fps)", "Conversion", "int", "Clips with more frames per second are reduced to this.", min=1, max=60),
    S("transcode.copy_ready", "Skip converting clips that are already ready", "Conversion", "bool",
      "H.264 files at exactly the screen size (and no more than the highest frame rate) are copied in seconds instead of converted, with no quality loss."),
    S("thumbnail.width", "Thumbnail width (px)", "Conversion", "int", min=60, max=800, hidden=True),
    S("thumbnail.height", "Thumbnail height (px)", "Conversion", "int", min=45, max=600, hidden=True),
    S("transcode.video_args", "ffmpeg video encoder arguments (one per line)", "Conversion", "lines",
      "Runs ffmpeg on the Pi.", advanced=True),
    S("transcode.ffmpeg", "ffmpeg program", "Conversion", "text", advanced=True),
    S("transcode.ffprobe", "ffprobe program", "Conversion", "text", advanced=True),
    S("youtube.format", "YouTube quality (yt-dlp format)", "YouTube", "text",
      "The default prefers H.264 up to 480p, which the Pi can decode in hardware."),
    S("youtube.timeout_s", "Give up on a download after (seconds)", "YouTube", "int", min=60, max=86400),
    S("youtube.yt_dlp", "yt-dlp program", "YouTube", "text", advanced=True),
    S("knob.enabled", "Use the hardware knob", "Knob", "bool", restart=True),
    S("knob.device", "Knob input device", "Knob", "text", "For example /dev/input/by-path/platform-rotary@11-event",
      restart=True, nullable=True),
    S("knob.effects", "Knob positions", "Knob", "effects",
      "The effect at each click of the knob, in order; it wraps around after the last one.", min=2, max=24),
    S("knob.invert", "Reverse the knob's direction", "Knob", "bool"),
    S("knob.events_per_notch", "Steps that must agree per click", "Knob", "int",
      "A click changes channel once this many of its steps go the same way. 2 ignores a stray step when you reverse direction (geared knobs); 1 reacts to the very first step.",
      min=1, max=8),
    S("knob.debounce_ms", "Ignore contact bounce for (ms)", "Knob", "int",
      "A click counts once; its extra signals are ignored until the knob has been still this long. Raise it if one click sometimes jumps two channels; lower it if quick turns miss clicks.",
      min=0, max=500),
    S("screen.power_animation", "Old-TV switch on and off", "TV effects", "bool",
      "Switching off squeezes the picture into a bright dot; switching on opens it up from a line."),
    S("screen.static_ms", "Static between clips (ms)", "TV effects", "int",
      "A burst of static when the next clip starts, like changing channels. 0 cuts straight to it.", min=0, max=3000),
    S("screen.effect_label", "Show the effect's name when the knob turns", "TV effects", "bool",
      "In green at the top right. Only for the knob: Random and Sequential changes don't show it."),
    S("screen.label_secs", "Effect name shows for (seconds)", "TV effects", "float", min=0.5, max=10, step=0.5),
    S("screen.clock", "VCR clock", "TV effects", "bool", "Shows the time at the bottom left now and then."),
    S("screen.clock_every_min", "Clock every (minutes)", "TV effects", "int",
      "On the wall clock's marks: 5 means on the hour, :05, :10…", min=1, max=60),
    S("screen.clock_secs", "Clock shows for (seconds)", "TV effects", "int", min=1, max=60),
    S("screen.clock_24h", "24-hour clock", "TV effects", "bool"),
    S("on_wake.reset", "Start fresh every time the screen turns on", "Switching on", "bool",
      "Turning the screen on (schedule, button or knob) puts clips and effects back to the modes below. "
      "The chosen effect, knob position, ticks and settings are kept."),
    S("on_wake.clip_mode", "Clips", "Switching on", "select", choices=["sequential", "random", "one"],
      labels={"sequential": "Sequential", "random": "Random", "one": "One"}),
    S("on_wake.repeats", "Repeats", "Switching on", "int", "Extra plays of each clip after the first.", min=0, max=100000),
    S("on_wake.time_limit_s", "Time limit (seconds)", "Switching on", "int",
      "0 means none. Random always needs one: 60 s if this is 0.", min=0, max=86400),
    S("on_wake.effect_mode", "Effects", "Switching on", "select", choices=["random", "sequential", "fixed"],
      labels={"random": "Random", "sequential": "Sequential", "fixed": "One"}),
    S("on_wake.effect_min_s", "Change effects every (shortest, seconds)", "Switching on", "float", min=1, max=3600),
    S("on_wake.effect_max_s", "Change effects every (longest, seconds)", "Switching on", "float", min=1, max=3600),
    S("screen.wake_delay_s", "Wait after switching on (seconds)", "TV effects", "float",
      "Screens take a moment to find the signal; the picture starts after this, so the switch-on isn't missed.",
      min=0, max=10, step=0.1),
    S("screen.zoom", "Picture size", "Fit to the glass", "float",
      "1 fills the screen. Lower shrinks the picture (black around it); higher crops the edges.",
      min=0.3, max=2, step=0.01, live=True),
    S("screen.stretch", "Picture width", "Fit to the glass", "float",
      "Widens (above 1) or narrows (below 1) the picture without changing its height.",
      min=0.5, max=2, step=0.01, live=True),
    S("screen.x", "Move left / right", "Fit to the glass", "float",
      "Negative moves the picture left, positive right (fraction of the screen width).",
      min=-0.5, max=0.5, step=0.005, live=True),
    S("screen.y", "Move up / down", "Fit to the glass", "float",
      "Negative moves the picture up, positive down (fraction of the screen height).",
      min=-0.5, max=0.5, step=0.005, live=True),
    S("screen.corner", "Corner rounding", "Fit to the glass", "float",
      "Rounds the picture's corners to match the tube's opening. 0 is square.",
      min=0, max=0.5, step=0.005, live=True),
    S("display.off_command", "Command that turns the screen off", "Screen", "text",
      "Runs when the screen sleeps.", advanced=True, nullable=True),
    S("display.on_command", "Command that turns the screen on", "Screen", "text",
      "Runs when the screen wakes.", advanced=True, nullable=True),
    S("player.type", "Video player", "Player", "select",
      "tube plays with live effects; mock only logs (testing).",
      restart=True, choices=["tube", "mock"], hidden=True),
    S("player.render_mode", "Screen mode", "Player", "text",
      "Like 800x600@60. Empty picks 800x600@60 when the screen offers it (clips are 800x600, so nothing is scaled).",
      restart=True, advanced=True, nullable=True),
    S("player.render_path", "tube-render program", "Player", "text", restart=True, advanced=True),
    S("player.render_shaders", "Effect shader folder", "Player", "text", restart=True, advanced=True),
    S("player.socket", "tube-render control socket", "Player", "text", restart=True, advanced=True),
]
SPECS = {s["key"]: s for s in SCHEMA}


def _validate_storage(v, label, used_roots):
    if not isinstance(v, list) or not v:
        raise TubeError("bad_settings", f"{label}: add at least one drive.")
    seen, out = set(), []
    for row in v:
        if not isinstance(row, dict):
            raise TubeError("bad_settings", f"{label}: each drive needs a name and a folder.")
        name = str(row.get("name", "")).strip()
        path = str(row.get("path", "")).strip()
        mount = str(row.get("mount_point") or "").strip()
        if not name or len(name) > 20 or name in seen:
            raise TubeError("bad_settings", f"{label}: drive names must be unique and 1–20 characters.")
        if not path.startswith("/"):
            raise TubeError("bad_settings", f"{label}: the folder for {name} must be a full path like /mnt/usb/tube.")
        if mount and not mount.startswith("/"):
            raise TubeError("bad_settings", f"{label}: the mount point for {name} must be a full path.")
        try:
            free = float(row.get("min_free_gb", 0))
        except (TypeError, ValueError):
            free = -1
        if not 0 <= free <= 1000:
            raise TubeError("bad_settings", f"{label}: the reserve for {name} must be between 0 and 1000 GB.")
        seen.add(name)
        item = {"name": name, "path": path, "min_free_gb": free}
        if mount:
            item["mount_point"] = mount
        out.append(item)
    missing = used_roots - seen
    if missing:
        raise TubeError("bad_settings", f"{label}: clips are stored on {', '.join(sorted(missing))}; "
                        "keep that drive in the list (or delete those clips first).")
    return out


def validate(spec, value, used_roots=frozenset()):
    label, kind = spec["label"], spec["type"]
    if kind == "bool":
        if not isinstance(value, bool):
            raise TubeError("bad_settings", f"{label}: must be on or off.")
        return value
    if kind in ("int", "float"):
        if isinstance(value, bool) or not isinstance(value, (int, float)):
            raise TubeError("bad_settings", f"{label}: must be a number.")
        if not spec["min"] <= value <= spec["max"]:
            raise TubeError("bad_settings", f"{label}: must be between {spec['min']:g} and {spec['max']:g}.")
        if kind == "int":
            if value != int(value):
                raise TubeError("bad_settings", f"{label}: must be a whole number.")
            return int(value)
        return float(value)
    if kind == "select":
        if value not in spec["choices"]:
            raise TubeError("bad_settings", f"{label}: choose one of {', '.join(spec['choices'])}.")
        return value
    if kind == "text":
        if value is None or (isinstance(value, str) and not value.strip()):
            if spec.get("nullable"):
                return None
            raise TubeError("bad_settings", f"{label}: can't be empty.")
        if not isinstance(value, str) or len(value) > 500:
            raise TubeError("bad_settings", f"{label}: must be text under 500 characters.")
        return value.strip()
    if kind == "lines":
        if not isinstance(value, list) or not all(isinstance(x, str) for x in value):
            raise TubeError("bad_settings", f"{label}: must be a list of lines.")
        return [x for x in (v.strip() for v in value) if x]
    if kind == "storage":
        return _validate_storage(value, label, used_roots)
    if kind == "effects":
        if not isinstance(value, list) or not spec["min"] <= len(value) <= spec["max"]:
            raise TubeError("bad_settings", f"{label}: pick {spec['min']} to {spec['max']} effects.")
        unknown = [v for v in value if v not in effects.NAMES]
        if unknown:
            raise TubeError("bad_settings", f"{label}: unknown effect {unknown[0]!r}.")
        if len(set(value)) != len(value):
            raise TubeError("bad_settings", f"{label}: each effect can only be on the knob once.")
        return list(value)
    raise TubeError("bad_settings", f"{label}: unsupported setting type.")


class Settings:
    """Edits the live config. Changes are saved to data_dir/settings.json, layered over the config file."""

    def __init__(self, cfg, store, on_password_change=None, on_change=None):
        self.cfg = cfg
        self.store = store
        self.on_password_change = on_password_change
        self.on_change = on_change  # (changed keys) -> None, for settings that apply at once
        self.pending_restart: set = set()

    def _unlocked(self) -> bool:
        return bool(self.cfg.get("allow_advanced_settings"))

    def describe(self) -> dict:
        items = []
        for spec in SCHEMA:
            key = spec["key"]
            if spec["hidden"] or (spec["advanced"] and not self._unlocked()):
                continue  # only list what can be meaningfully changed here
            items.append({**spec, "value": config.get_path(self.cfg, key),
                          "file_value": config.get_path(self.cfg["_file_values"], key),
                          "overridden": key in self.cfg["_overrides"]})
        return {"settings": items, "restart_pending": sorted(self.pending_restart),
                "advanced_unlocked": self._unlocked()}

    def update(self, changes: dict) -> dict:
        if not isinstance(changes, dict) or not changes:
            raise TubeError("bad_settings", "Nothing to change.")
        used = {c.get("root") for c in self.store.clips() if c.get("type") == "file" and c.get("root")}
        clean = {}
        for key, value in changes.items():
            spec = SPECS.get(key)
            if not spec:
                raise TubeError("bad_settings", f"Unknown setting: {key}.")
            if spec["advanced"] and not self._unlocked():
                raise TubeError("locked", f"“{spec['label']}” runs commands on the Pi, so it can't be edited here. "
                                'To allow it, set "allow_advanced_settings": true in the config file and restart.', 403)
            clean[key] = validate(spec, value, used)
        for key, value in clean.items():
            config.set_path(self.cfg, key, value)
            if value == config.get_path(self.cfg["_file_values"], key):
                self.cfg["_overrides"].pop(key, None)  # same as the config file: no override needed
            else:
                self.cfg["_overrides"][key] = value
            if SPECS[key]["restart"]:
                self.pending_restart.add(key)
        config.save_overrides(self.cfg)
        self._changed(set(clean))
        return self.describe()

    def _changed(self, keys):
        if self.on_change:
            try:
                self.on_change(keys)
            except Exception:
                pass  # saved either way; the player picks it up on its next restart

    def reset(self, key: str) -> dict:
        spec = SPECS.get(key)
        if not spec:
            raise TubeError("bad_settings", f"Unknown setting: {key}.")
        if spec["advanced"] and not self._unlocked():
            raise TubeError("locked", "That setting is locked.", 403)
        config.set_path(self.cfg, key, copy.deepcopy(config.get_path(self.cfg["_file_values"], key)))
        self.cfg["_overrides"].pop(key, None)
        config.save_overrides(self.cfg)
        if spec["restart"]:
            self.pending_restart.add(key)
        self._changed({key})
        return self.describe()

    def change_password(self, current: str, new: str):
        if not hmac.compare_digest(str(current).encode(), self.cfg["password"].encode()):
            raise TubeError("bad_password", "The current password is wrong.", 401)
        if len(new) < 10 or len(new) > 200:
            raise TubeError("bad_settings", "Pick a password of at least 10 characters.")
        self.cfg["password"] = new
        self.cfg["_overrides"]["password"] = new
        config.save_overrides(self.cfg)
        if self.on_password_change:
            self.on_password_change()
