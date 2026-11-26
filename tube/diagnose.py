"""Measure how the Pi copes with effects. Run on the Pi while a clip is playing:

    cd /opt/tube && sudo -u tube python3 -m tube.diagnose /etc/tube/config.json

It switches through every effect twice (cold, then warm) on the running mpv and reports how long each switch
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
from .effects import IDS, SHADER_DIR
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
    path = None if effect == "none" else os.path.join(SHADER_DIR, effect + ".glsl")
    t0 = time.monotonic()
    try:
        ipc_command(sock, ["set_property", "glsl-shaders", [path] if path else []], timeout)
        return time.monotonic() - t0, None
    except PlayerError as e:
        return time.monotonic() - t0, str(e)


def run(cfg: dict, out=print, settle: float = 3.0, timeout: float = 60.0, force: bool = False) -> int:
    sock = cfg["player"]["socket"]
    db = os.path.join(cfg["data_dir"], "db.json")
    if not force and os.path.exists(db):
        try:
            mode = json.load(open(db))["state"]["effect"]["mode"]
        except Exception:
            mode = None
        if mode == "random":
            out("Effects are in Random mode, so tube would change effects while this runs.")
            out("Set Effects to 'One effect' (None) on the Playback tab first, then run this again.")
            return 2
    out("== Pi ==")
    out("load average : " + (open("/proc/loadavg").read().split()[:3].__repr__() if os.path.exists("/proc/loadavg") else "?"))
    for label, cmd in (("throttled    ", ["vcgencmd", "get_throttled"]), ("temperature  ", ["vcgencmd", "measure_temp"])):
        v = _sh(cmd)
        if v:
            out(f"{label}: {v}")
    out("== mpv ==")
    ver = _prop(sock, "mpv-version")
    if ver is None:
        out(f"Can't talk to mpv on {sock}. Is the tube service running, and are you running this as the tube user?")
        return 1
    out(f"version      : {ver}")
    for name in ("current-vo", "hwdec-current", "width", "height", "path"):
        out(f"{name:13}: {_prop(sock, name)}")
    if _prop(sock, "path") is None:
        out("No clip is playing. Start one in the panel, then run this again (shaders only compile while video is on screen).")
        return 1

    names = ["none"] + [i for i in IDS if i != "none"]
    out("\n== switching effects (cold = first time since the service started or last seen) ==")
    out(f"{'effect':12} {'cold':>10} {'fps':>6} {'dropped':>8}   {'warm':>10}")
    cold, rows = {}, []
    for pass_no in (1, 2):
        for name in names:
            d0 = (_prop(sock, "frame-drop-count") or 0) + (_prop(sock, "vo-delayed-frame-count") or 0)
            took, err = _switch(sock, name, timeout)
            if pass_no == 1:
                time.sleep(settle)
                fps = _prop(sock, "estimated-vf-fps")
                d1 = (_prop(sock, "frame-drop-count") or 0) + (_prop(sock, "vo-delayed-frame-count") or 0)
                cold[name] = (took, err, fps, d1 - d0)
            else:
                took0, err0, fps, drops = cold[name]
                fmt = lambda t, e: "TIMEOUT" if e and "in time" in e else ("ERROR" if e else f"{t:.2f} s")
                out(f"{name:12} {fmt(took0, err0):>10} {(f'{fps:.1f}' if isinstance(fps, (int, float)) else '?'):>6} {drops:>8}   {fmt(took, err):>10}")
                rows.append((name, took0, took, err0 or err))
    _switch(sock, "none", timeout)
    bad = [r for r in rows if r[3]]
    out("\n== summary ==")
    out(f"slowest cold switch: {max(r[1] for r in rows):.2f} s   slowest warm switch: {max(r[2] for r in rows):.2f} s")
    if bad:
        out("Problems with: " + ", ".join(r[0] for r in bad))
        out("Look for shader errors with:  journalctl -u tube -n 60 --no-pager | grep -i -E 'shader|compile|error|fail'")
    out("Send me this whole output.")
    return 0


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("config", nargs="?", help="path to the config file (default: $TUBE_CONFIG)")
    ap.add_argument("--force", action="store_true", help="run even if effects are in Random mode")
    args = ap.parse_args(argv)
    return run(config.load(args.config), force=args.force)


if __name__ == "__main__":
    sys.exit(main())
