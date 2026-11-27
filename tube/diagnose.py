"""Measure how the Pi copes with effects. Run on the Pi while a clip is playing:

    cd /opt/tube && sudo -u tube python3 -m tube.diagnose /etc/tube/config.json

It switches through every effect twice on the running tube-render and reports how long each switch
took, the frame rate and dropped frames, plus the Pi's load, temperature and throttling.
"""
from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
import time

from . import config
from .effects import IDS
from .player import PlayerError, ipc_command


def _sh(cmd: list) -> str:
    try:
        return subprocess.run(cmd, capture_output=True, text=True, timeout=5).stdout.strip()
    except Exception:
        return ""


def _prop(sock, name):
    try:
        return ipc_command(sock, ["get_property", name], 5)
    except PlayerError:
        return None


def _switch(sock, effect, timeout):
    t0 = time.monotonic()
    try:
        ipc_command(sock, ["set_property", "effect", effect], timeout)
        return time.monotonic() - t0, None
    except PlayerError as e:
        return time.monotonic() - t0, str(e)


def run(cfg: dict, out=print, settle: float = 3.0, timeout: float = 10.0, force: bool = False) -> int:
    sock = cfg["player"]["socket"]
    db = os.path.join(cfg["data_dir"], "db.json")
    if not force and os.path.exists(db):
        try:
            mode = json.load(open(db))["state"]["effect"]["mode"]
        except Exception:
            mode = None
        if mode in ("random", "sequential"):
            out("Effects change on their own right now, so tube would switch effects while this runs.")
            out("Set Effects to One (None) on the Playback tab first, then run this again.")
            return 2
    out("== Pi ==")
    out("load average : " + (open("/proc/loadavg").read().split()[:3].__repr__() if os.path.exists("/proc/loadavg") else "?"))
    for label, cmd in (("throttled    ", ["vcgencmd", "get_throttled"]), ("temperature  ", ["vcgencmd", "measure_temp"])):
        v = _sh(cmd)
        if v:
            out(f"{label}: {v}")
    out("== tube-render ==")
    ver = _prop(sock, "version")
    if ver is None:
        out(f"Can't talk to tube-render on {sock}. Is the tube service running, and are you running this as the tube user?")
        return 1
    out(f"version      : {ver}")
    for name in ("width", "height", "path"):
        out(f"{name:13}: {_prop(sock, name)}")
    if _prop(sock, "path") is None:
        out("No clip is playing. Start one in the panel, then run this again.")
        return 1

    out("\n== switching effects ==")
    out(f"{'effect':14} {'switch':>9} {'fps':>6} {'dropped':>8}")
    rows = []
    for name in IDS:
        d0 = _prop(sock, "frame-drop-count") or 0
        took, err = _switch(sock, name, timeout)
        time.sleep(settle)
        fps = _prop(sock, "estimated-vf-fps")
        drops = (_prop(sock, "frame-drop-count") or 0) - d0
        shown = "TIMEOUT" if err and "in time" in err else ("ERROR" if err else f"{took * 1000:.0f} ms")
        out(f"{name:14} {shown:>9} {(f'{fps:.1f}' if isinstance(fps, (int, float)) else '?'):>6} {drops:>8}")
        rows.append((name, took, err, drops))
    _switch(sock, "none", timeout)
    out("\n== summary ==")
    out(f"slowest switch: {max(r[1] for r in rows) * 1000:.0f} ms   dropped frames: {sum(r[3] for r in rows)}")
    bad = [r[0] for r in rows if r[2]]
    if bad:
        out("Problems with: " + ", ".join(bad))
        out("Look for errors with:  journalctl -u tube -n 60 --no-pager")
    return 0


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("config", nargs="?", help="path to the config file (default: $TUBE_CONFIG)")
    ap.add_argument("--force", action="store_true", help="run even if effects change on their own")
    args = ap.parse_args(argv)
    return run(config.load(args.config), force=args.force)


if __name__ == "__main__":
    sys.exit(main())
