from __future__ import annotations

import glob
import json
import logging
import os
import re
import subprocess
import threading
import urllib.parse
import urllib.request

from . import media
from .util import TubeError, lowprio

log = logging.getLogger("tube.youtube")
ALLOWED_HOSTS = {"youtube.com", "www.youtube.com", "m.youtube.com", "music.youtube.com", "youtu.be"}
ID_RE = re.compile(r"^[A-Za-z0-9_-]{6,20}$")


def normalize(url: str) -> str:
    url = (url or "").strip()
    p = urllib.parse.urlparse(url)
    if p.scheme not in ("http", "https") or (p.hostname or "").lower() not in ALLOWED_HOSTS:
        raise TubeError("bad_url", "That doesn't look like a YouTube link. Paste a youtube.com or youtu.be URL.")
    return url


def _run(cmd, timeout):
    try:
        return subprocess.run(lowprio(cmd), capture_output=True, text=True, timeout=timeout)
    except FileNotFoundError:
        raise TubeError("yt_dlp_missing",
                        "yt-dlp isn't installed on the Pi (pipx install yt-dlp, then restart the service).", 500)
    except subprocess.TimeoutExpired:
        raise TubeError("youtube_timeout", "YouTube took too long to answer. Check the Pi's internet connection.", 504)


def _last_error(stderr: str) -> str:
    lines = [l for l in (stderr or "").strip().splitlines() if l.strip()]
    return lines[-1][:300] if lines else "unknown error"


def fetch_info(url: str, cfg: dict) -> dict:
    r = _run([cfg["youtube"]["yt_dlp"], "--no-playlist", "--skip-download", "--dump-single-json",
              "--no-warnings", "--", url], 90)
    if r.returncode != 0:
        raise TubeError("youtube_failed", "YouTube wouldn't give us that video: " + _last_error(r.stderr), 502)
    info = json.loads(r.stdout)
    vid = str(info.get("id", ""))
    if not ID_RE.match(vid):
        raise TubeError("youtube_failed", "YouTube returned an unexpected video id.", 502)
    return {"id": vid, "title": info.get("title") or vid, "duration": info.get("duration") or 0,
            "thumbnail": info.get("thumbnail")}


def fetch_thumbnail(url: str | None, dest: str) -> bool:
    if not url:
        return False
    p = urllib.parse.urlparse(url)
    if p.scheme != "https" or not (p.hostname or "").lower().endswith((".ytimg.com", ".ggpht.com")):
        return False
    try:
        with urllib.request.urlopen(url, timeout=15) as resp:
            data = resp.read(3 * 1024 * 1024)
        with open(dest, "wb") as f:
            f.write(data)
        return True
    except Exception as e:  # thumbnails are optional
        log.warning("thumbnail fetch failed: %s", e)
        return False


# Cached videos are converted to the screen format like uploads (800x600 H.264, regular MP4).
# YouTube serves fragmented MP4 that the renderer can't read, and sometimes VP9/AV1, which the
# Pi can't decode in hardware. Files cached before this change (other names) are just evicted.
CACHE_SUFFIX = ".tube.mp4"


def cached_path(cache_dir: str, vid: str) -> str | None:
    p = os.path.join(cache_dir, vid + CACHE_SUFFIX)
    return p if os.path.isfile(p) else None


def download(url: str, vid: str, cache_dir: str, cfg: dict, cancel: threading.Event | None = None) -> str:
    os.makedirs(cache_dir, exist_ok=True)
    y = cfg["youtube"]
    r = _run([y["yt_dlp"], "--no-playlist", "--no-progress", "--no-warnings", "-q", "-f", y["format"],
              "-o", os.path.join(cache_dir, vid + ".src.%(ext)s"), "--", url], y.get("timeout_s", 900))
    srcs = [p for p in glob.glob(os.path.join(cache_dir, vid + ".src.*")) if not p.endswith((".part", ".ytdl"))]
    if r.returncode != 0 or not srcs:
        for p in glob.glob(os.path.join(cache_dir, vid + ".src.*")):
            _remove(p)
        raise TubeError("youtube_failed", "Couldn't download this video: " + _last_error(r.stderr), 502)
    dst = os.path.join(cache_dir, vid + CACHE_SUFFIX)
    tmp = dst + ".tmp"
    try:
        info = media.probe(srcs[0], cfg)
        media.convert(srcs[0], tmp, info, cfg, lambda p: None, cancel or threading.Event())
        os.replace(tmp, dst)
    finally:
        for p in srcs + [tmp]:
            _remove(p)
    return dst


def _remove(p: str):
    try:
        os.remove(p)
    except FileNotFoundError:
        pass


def evict(cache_dir: str, max_bytes: int, keep: set):
    """Delete the least recently used cached videos until the cache fits."""
    try:
        files = [os.path.join(cache_dir, f) for f in os.listdir(cache_dir)]
    except FileNotFoundError:
        return
    # Only tube's own cached videos: whatever folder the setting points at, nothing else is touched.
    files = [f for f in files if f.endswith(CACHE_SUFFIX) and os.path.isfile(f)]
    total = sum(os.path.getsize(f) for f in files)
    for f in sorted(files, key=os.path.getmtime):
        if total <= max_bytes:
            break
        if os.path.basename(f).split(".")[0] in keep:
            continue
        total -= os.path.getsize(f)
        os.remove(f)


def cache_usage(cache_dir: str) -> int:
    try:
        return sum(os.path.getsize(os.path.join(cache_dir, f)) for f in os.listdir(cache_dir)
                   if os.path.isfile(os.path.join(cache_dir, f)))
    except FileNotFoundError:
        return 0
