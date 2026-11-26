from __future__ import annotations

import json
import logging
import random
import subprocess
import threading
from collections import deque

from .util import Canceled, TubeError, lowprio


def _tail(text: str, n: int = 400) -> str:
    text = (text or "").strip()
    return text[-n:] if len(text) > n else text


def probe(path: str, cfg: dict) -> dict:
    t = cfg["transcode"]
    cmd = [t["ffprobe"], "-v", "error", "-print_format", "json", "-show_streams", "-show_format", path]
    try:
        out = subprocess.run(cmd, capture_output=True, text=True, timeout=60)
    except FileNotFoundError:
        raise TubeError("ffmpeg_missing", "ffprobe isn't installed on the Pi (sudo apt install ffmpeg).", 500)
    except subprocess.TimeoutExpired:
        raise TubeError("unsupported_format", "Reading this file took too long; it may be corrupt.", 415)
    if out.returncode != 0:
        raise TubeError("unsupported_format",
                        "This file isn't a video or animation ffmpeg can read: " + _tail(out.stderr.replace(path, "the file"), 200), 415)
    data = json.loads(out.stdout or "{}")
    v = next((s for s in data.get("streams", []) if s.get("codec_type") == "video"), None)
    if not v:
        raise TubeError("unsupported_format", "No video found in this file.", 415)
    try:
        duration = float(v.get("duration") or data.get("format", {}).get("duration") or 0)
    except ValueError:
        duration = 0.0
    try:
        frames = int(v.get("nb_frames") or 0)
    except ValueError:
        frames = 0
    if duration <= 0 and frames <= 1:
        raise TubeError("unsupported_format", "This looks like a still image, not a clip.", 415)
    fps = 0.0
    try:
        num, den = (v.get("r_frame_rate") or "0/1").split("/")
        fps = float(num) / float(den) if float(den) else 0.0
    except ValueError:
        pass
    return {"width": int(v.get("width") or 0), "height": int(v.get("height") or 0),
            "duration": duration, "fps": fps, "codec": v.get("codec_name")}


def build_vf(info: dict, t: dict) -> str:
    w, h, fl = t["width"], t["height"], t.get("scale_flags", "bicubic")
    parts = []
    if info.get("fps") and info["fps"] > t["fps_max"] + 0.5:
        parts.append(f"fps={t['fps_max']}")
    fit = t.get("fit", "fit")
    if fit == "fill":
        parts += [f"scale={w}:{h}:force_original_aspect_ratio=increase:flags={fl}", f"crop={w}:{h}"]
    elif fit == "stretch":
        parts.append(f"scale={w}:{h}:flags={fl}")
    else:
        parts += [f"scale={w}:{h}:force_original_aspect_ratio=decrease:flags={fl}",
                  f"pad={w}:{h}:(ow-iw)/2:(oh-ih)/2:color=black"]
    parts += ["setsar=1", "format=yuv420p"]
    return ",".join(parts)


def transcode(src: str, dst_tmp: str, info: dict, cfg: dict, progress, cancel: threading.Event):
    """Converts to the screen format. On a Pi Zero, decoding H.264 sources in hardware plus the
    fast_bilinear scaler made this 1.8x faster (854x480 -> 800x600: 59.5 s -> 32.5 s per 10 s).
    If the hardware decoder can't take a file, it falls back to software decoding."""
    t = cfg["transcode"]
    if t.get("hw_decode") and info.get("codec") == "h264":
        try:
            return _transcode(src, dst_tmp, info, t, progress, cancel, ["-c:v", "h264_v4l2m2m"])
        except TubeError as e:
            if cancel.is_set():
                raise
            logging.getLogger("tube.media").warning("hardware decode failed, retrying in software: %s", e.message)
    return _transcode(src, dst_tmp, info, t, progress, cancel, [])


def _transcode(src, dst_tmp, info, t, progress, cancel, decoder_args):
    cmd = [t["ffmpeg"], "-nostdin", "-y", "-loglevel", "error", "-progress", "pipe:1", "-nostats",
           *decoder_args, "-i", src, "-an", "-sn", "-dn", "-vf", build_vf(info, t), *t["video_args"],
           "-pix_fmt", "yuv420p", "-movflags", "+faststart", "-f", "mp4", dst_tmp]
    try:
        proc = subprocess.Popen(lowprio(cmd), stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
    except FileNotFoundError:
        raise TubeError("ffmpeg_missing", "ffmpeg isn't installed on the Pi (sudo apt install ffmpeg).", 500)
    errlines: deque = deque(maxlen=12)

    def drain():
        for line in proc.stderr:
            errlines.append(line.rstrip())

    def watch():
        while proc.poll() is None:
            if cancel.wait(0.5):
                proc.kill()
                return

    threading.Thread(target=drain, daemon=True).start()
    threading.Thread(target=watch, daemon=True).start()
    dur = info.get("duration") or 0
    for line in proc.stdout:
        key, _, val = line.strip().partition("=")
        if key in ("out_time_us", "out_time_ms") and dur > 0:
            try:
                progress(min(0.99, int(val) / 1e6 / dur))
            except ValueError:
                pass
    rc = proc.wait()
    if cancel.is_set():
        raise Canceled()
    if rc != 0:
        msg = _tail(" ".join(errlines))
        hint = ""
        if "h264_v4l2m2m" in msg or "Unknown encoder" in msg or "Encoder" in msg:
            hint = " Check transcode.video_args in the config."
        raise TubeError("transcode_failed", "Conversion failed: " + msg + hint, 500)


def make_thumbnail(video: str, out_jpg: str, duration: float, cfg: dict):
    """One frame from around the middle of the clip (clip starts/ends are often black)."""
    th = cfg["thumbnail"]
    ts = max(0.0, duration * random.uniform(0.45, 0.55))
    cmd = [cfg["transcode"]["ffmpeg"], "-nostdin", "-y", "-loglevel", "error", "-ss", f"{ts:.3f}",
           "-i", video, "-frames:v", "1",
           "-vf", f"scale={th['width']}:{th['height']}:force_original_aspect_ratio=decrease,"
                  f"pad={th['width']}:{th['height']}:(ow-iw)/2:(oh-ih)/2:color=black",
           "-q:v", "5", out_jpg]
    r = subprocess.run(lowprio(cmd), capture_output=True, text=True, timeout=120)
    if r.returncode != 0:
        raise TubeError("thumbnail_failed", "Couldn't make a thumbnail: " + _tail(r.stderr, 200), 500)
