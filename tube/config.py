from __future__ import annotations

import copy
import json
import os

from .effects import DEFAULT_KNOB_EFFECTS

DEFAULTS = {
    "bind": "0.0.0.0",
    "port": 80,
    "password": "change-me",
    "allow_advanced_settings": False,  # config-file only: lets the Settings tab edit command-running values
    "session_days": 30,
    "max_devices": 2,  # signed-in devices using the panel at the same time
    "lan_only": True,
    "data_dir": "/var/lib/tube",
    # Storage roots are tried in order: the first one with room wins.
    "storage": [
        {"name": "SD", "path": "/var/lib/tube/clips", "min_free_gb": 2},
    ],
    "max_upload_gb": 10,
    "cache": {"max_gb": 5.0, "dir": None},
    "player": {
        "type": "tube",  # "tube" (tube-render: hardware decode, live effects) or "mock" (logs only, for testing)
        "socket": "/run/tube/render.sock",
        "render_path": "/opt/tube/bin/tube-render",
        "render_shaders": "/opt/tube/render/shaders",
        "render_mode": None,  # e.g. "800x600@60"; default: 800x600@60 if the screen offers it
    },
    "display": {"off_command": None, "on_command": None},
    # Old-TV touches and where the picture sits on the tube's glass (tube player only; changes apply live).
    "screen": {
        "power_animation": True,  # collapse to a dot when switching off, open up from a line when switching on
        "static_ms": 400,         # static between clips (0 = a plain cut)
        "effect_label": True,     # the effect's name at the top right when the knob turns...
        "label_secs": 3.0,        # ...for this long
        "clock": True,            # VCR-style time at the bottom left...
        "clock_every_min": 5,     # ...on every 5-minute mark of the wall clock...
        "clock_secs": 10,         # ...for 10 seconds
        "clock_24h": False,
        "wake_delay_s": 1.5,      # after switching on, give the screen time to find the signal
        "zoom": 1.0, "stretch": 1.0, "x": 0.0, "y": 0.0, "corner": 0.0,
    },
    # Every switch-on starts fresh: clips and effects go back to these (time_limit_s 0 = none).
    "on_wake": {"reset": True, "clip_mode": "sequential", "repeats": 0, "time_limit_s": 0,
                "effect_mode": "random", "effect_min_s": 2, "effect_max_s": 20},
    # effects: the effect at each knob position, in order. events_per_notch: steps that must agree
    # before a click counts. debounce_ms: the stillness that ends a click.
    "knob": {"enabled": False, "device": None, "invert": False, "effects": list(DEFAULT_KNOB_EFFECTS),
             "events_per_notch": 1, "debounce_ms": 80},
    "transcode": {
        "ffmpeg": "ffmpeg",
        "ffprobe": "ffprobe",
        "width": 800,
        "height": 600,
        "fit": "stretch",  # stretch | fit (black bars) | fill (crop)
        # fast_bilinear is ~1.8x faster than bicubic on a Pi Zero (slightly softer); "neighbor" keeps pixel art crisp
        "scale_flags": "fast_bilinear",
        "hw_decode": True,  # decode H.264 sources with the Pi's hardware decoder (falls back to software)
        "fps_max": 30,
        "copy_ready": True,  # files already H.264 at the screen size are copied, not re-encoded
        "video_args": ["-c:v", "libx264", "-preset", "veryfast", "-crf", "23"],
    },
    "thumbnail": {"width": 240, "height": 180},
    "youtube": {
        "yt_dlp": "yt-dlp",
        "format": "bv*[vcodec^=avc1][height<=480]/bv*[height<=480]/b[height<=480]",
        "timeout_s": 900,
    },
}


def _merge(base: dict, over: dict) -> dict:
    for k, v in over.items():
        if isinstance(v, dict) and isinstance(base.get(k), dict):
            _merge(base[k], v)
        else:
            base[k] = v
    return base


def load(path: str | None = None) -> dict:
    path = path or os.environ.get("TUBE_CONFIG")
    cfg = copy.deepcopy(DEFAULTS)
    if path:
        with open(path, "r", encoding="utf-8") as f:
            _merge(cfg, json.load(f))
    cfg["_file_values"] = copy.deepcopy({k: v for k, v in cfg.items() if not k.startswith("_")})
    ov_path = os.path.join(cfg["data_dir"], "settings.json")
    cfg["_overrides_path"] = ov_path
    cfg["_overrides"] = {}
    if os.path.exists(ov_path):
        with open(ov_path, "r", encoding="utf-8") as f:
            cfg["_overrides"] = json.load(f)
        for dotted, value in cfg["_overrides"].items():
            set_path(cfg, dotted, value)
    return cfg


def get_path(cfg: dict, dotted: str):
    cur = cfg
    for part in dotted.split("."):
        cur = cur[part]
    return cur


def set_path(cfg: dict, dotted: str, value):
    parts = dotted.split(".")
    cur = cfg
    for part in parts[:-1]:
        cur = cur.setdefault(part, {})
    cur[parts[-1]] = value


def save_overrides(cfg: dict):
    tmp = cfg["_overrides_path"] + ".tmp"
    os.makedirs(os.path.dirname(cfg["_overrides_path"]), exist_ok=True)
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(cfg["_overrides"], f, indent=1)
    os.chmod(tmp, 0o600)
    os.replace(tmp, cfg["_overrides_path"])
