from __future__ import annotations

import shutil
import threading
import uuid


class TubeError(Exception):
    """An error with a stable code and a message that is safe to show in the UI."""

    def __init__(self, code: str, message: str, status: int = 400):
        super().__init__(message)
        self.code = code
        self.message = message
        self.status = status


class Canceled(Exception):
    pass


def after(seconds: float, fn, *args) -> threading.Timer:
    """Runs fn(*args) once, `seconds` from now, on a daemon thread."""
    t = threading.Timer(seconds, fn, args)
    t.daemon = True
    t.start()
    return t


def lowprio(cmd: list) -> list:
    """Background work (conversions, yt-dlp) at the lowest priority, so it can't starve playback."""
    nice = shutil.which("nice")
    if nice and shutil.which(cmd[0]):
        return [nice, "-n", "19", *cmd]
    return cmd


def new_id() -> str:
    return uuid.uuid4().hex[:10]


def fmt_bytes(n) -> str:
    n = float(n)
    for unit in ("B", "KB", "MB", "GB", "TB"):
        if abs(n) < 1024 or unit == "TB":
            return f"{n:.0f} {unit}" if unit == "B" else f"{n:.1f} {unit}"
        n /= 1024
    return str(n)
