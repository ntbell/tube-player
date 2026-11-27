"""End-to-end smoke test: real HTTP server, real ffmpeg, mock player, fake yt-dlp.

Run:  python3 tests/smoke.py
"""
from __future__ import annotations

import json
import os
import shutil
import stat
import subprocess
import sys
import tempfile
import threading
import time
import urllib.error
import urllib.request

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from tube import config  # noqa: E402
from tube.controller import Controller  # noqa: E402
from tube.library import Library  # noqa: E402
from tube.player import make_player  # noqa: E402
from tube.schedule import Scheduler  # noqa: E402
from tube.server import App, make_server  # noqa: E402
from tube.settings import Settings  # noqa: E402
from tube import effects as fxmod, media  # noqa: E402
from datetime import datetime  # noqa: E402
from tube import diagnose  # noqa: E402
from tube.player import PlayerError, PlayerTimeout, ipc_command  # noqa: E402
from tube.util import lowprio  # noqa: E402
import socket as _socket  # noqa: E402
from tube.storage import Storage  # noqa: E402
from tube.store import Store  # noqa: E402

PORT = 18080
BASE = f"http://127.0.0.1:{PORT}"
# On a Raspberry Pi (ARM), convert with the hardware encoder like the real config and allow far longer
# waits: a Pi Zero needs ~2 min to convert a 3 s 720p clip with libx264, ~30 s with h264_v4l2m2m.
ON_PI = os.uname().machine.startswith(("arm", "aarch64"))
SLOW = 15 if ON_PI else 1
tmp = tempfile.mkdtemp(prefix="tube-test-")
passed = 0


def ok(cond, label):
    global passed
    if not cond:
        print("FAIL:", label)
        sys.exit(1)
    passed += 1
    print("  ok -", label)


def ff(*args):
    subprocess.run(["ffmpeg", "-nostdin", "-y", "-loglevel", "error", *args], check=True)


# ---- media fixtures ------------------------------------------------------
gif = os.path.join(tmp, "spin.gif")
mp4 = os.path.join(tmp, "wide.mp4")
big = os.path.join(tmp, "long.mp4")
junk = os.path.join(tmp, "notes.txt")
ff("-f", "lavfi", "-i", "testsrc=duration=2:size=320x240:rate=10", gif)
ff("-f", "lavfi", "-i", "testsrc=duration=3:size=1280x720:rate=30", "-c:v", "libx264", "-pix_fmt", "yuv420p", mp4)
ff("-f", "lavfi", "-i", "testsrc2=duration=40:size=1280x720:rate=30", "-c:v", "libx264", "-preset", "ultrafast", big)
open(junk, "w").write("this is not a video")

fake = os.path.join(tmp, "fake-yt-dlp")
with open(fake, "w") as f:
    f.write(f"""#!/usr/bin/env python3
import json, shutil, sys
a = sys.argv[1:]
if "--dump-single-json" in a:
    if a[-1].endswith("BAD"):
        sys.stderr.write("ERROR: Video unavailable\\n"); sys.exit(1)
    print(json.dumps({{"id": "abcdefghijk", "title": "Fake Video", "duration": 5, "thumbnail": None}}))
else:
    out = a[a.index("-o") + 1].replace("%(ext)s", "mp4")
    shutil.copy({mp4!r}, out)
""")
os.chmod(fake, os.stat(fake).st_mode | stat.S_IEXEC)

# ---- app -----------------------------------------------------------------
cfg_path = os.path.join(tmp, "config.json")
file_cfg = {"bind": "127.0.0.1", "port": PORT, "password": "pw", "data_dir": os.path.join(tmp, "data"),
            "max_upload_gb": 0.01,
            "storage": [{"name": "USB", "path": os.path.join(tmp, "usb"), "min_free_gb": 0},
                        {"name": "SD", "path": os.path.join(tmp, "sd"), "min_free_gb": 0}],
            "player": {"type": "mock"}, "youtube": {"yt_dlp": fake}}
if ON_PI:
    file_cfg["transcode"] = {"video_args": ["-c:v", "h264_v4l2m2m", "-b:v", "3M"]}
json.dump(file_cfg, open(cfg_path, "w"))
cfg = config.load(cfg_path)
os.makedirs(cfg["data_dir"])
store = Store(os.path.join(cfg["data_dir"], "db.json"))
storage = Storage(cfg)
library = Library(cfg, store, storage)
player = make_player(cfg)
controller = Controller(cfg, store, library, player)
clock = {"t": datetime(2026, 11, 24, 12, 0)}
scheduler = Scheduler(store, controller, now=lambda: clock["t"], synced=lambda: True)
settings = Settings(cfg, store, on_change=controller.on_settings_changed)
controller.start()
app = App(cfg, store, storage, library, controller, settings, scheduler)
settings.on_password_change = app.refresh_key
srv = make_server(app)
threading.Thread(target=srv.serve_forever, daemon=True).start()

cookie = ""


def req(method, path, body=None, raw=None, headers=None, auth=True):
    h = {"X-Requested-With": "tube"} if auth else {}
    if cookie and auth:
        h["Cookie"] = cookie
    data = raw
    if body is not None:
        data = json.dumps(body).encode()
        h["Content-Type"] = "application/json"
    h.update(headers or {})
    r = urllib.request.Request(BASE + path, data=data, method=method, headers=h)

    class NoRedirect(urllib.request.HTTPRedirectHandler):
        def redirect_request(self, *a, **k):
            return None

    try:
        with urllib.request.build_opener(NoRedirect).open(r, timeout=30) as resp:
            raw_out = resp.read()
            return resp.status, (json.loads(raw_out) if resp.headers.get("Content-Type", "").startswith("application/json") else raw_out), resp
    except urllib.error.HTTPError as e:
        raw_out = e.read()
        try:
            return e.code, json.loads(raw_out), e
        except ValueError:
            return e.code, raw_out, e


def upload(path):
    size = os.path.getsize(path)
    s, j, _ = req("POST", "/api/uploads/check", {"name": os.path.basename(path), "size": size})
    if s != 200:
        return s, j
    with open(path, "rb") as f:
        s, j, _ = req("PUT", "/api/uploads/" + j["upload_id"], raw=f.read())
    return s, j


def clips():
    return req("GET", "/api/clips")[1]["clips"]


def status():
    return req("GET", "/api/status")[1]


def wait(cond, label, timeout=60):
    end = time.time() + timeout * SLOW
    while time.time() < end:
        if cond():
            return
        time.sleep(0.1)
    print("TIMEOUT:", label)
    sys.exit(1)


def step_and_wait(fn):
    """Trigger a clip change and wait until the player has been told to play something else."""
    before = player.file
    fn()
    wait(lambda: player.file != before, "clip changed")
    return status()["current_id"]


def probe(path):
    out = subprocess.run(["ffprobe", "-v", "error", "-print_format", "json", "-show_streams", path],
                         capture_output=True, text=True).stdout
    return json.loads(out)["streams"]


try:
    print("defaults")
    ok(config.DEFAULTS["cache"]["max_gb"] == 5.0, "YouTube cache defaults to 5 GB")
    ok(config.DEFAULTS["transcode"]["fit"] == "stretch", "stretch is the default fit")
    st = store.state()
    ok(st["effect"]["mode"] == "random" and st["randomizer"]["duration"] == {"mode": "range", "fixed": 10, "min": 2, "max": 20},
       "effects default to Random, 2-20 s")
    ok(st["playback"] == {"mode": "sequential", "loops": 0, "max_seconds": None}, "playback defaults to Sequential, 0 loops, full length")
    ok("pad=" not in media.build_vf({"fps": 30}, cfg["transcode"]) and "scale=800:600:flags" in media.build_vf({"fps": 30}, cfg["transcode"]),
       "default conversion stretches (no black bars)")

    print("ready clips are copied, not converted")
    t = cfg["transcode"]
    ready_mp4 = os.path.join(tmp, "ready.mp4")
    ff("-f", "lavfi", "-i", "testsrc=duration=2:size=800x600:rate=25", "-f", "lavfi", "-i", "sine=duration=2",
       "-c:v", "libx264", "-preset", "ultrafast", "-pix_fmt", "yuv420p", "-c:a", "aac", "-shortest", ready_mp4)
    ri = media.probe(ready_mp4, cfg)
    ok(media.can_copy(ri, t), f"an 800x600 H.264 file qualifies: {ri['profile']} {ri['pix_fmt']} L{ri['level']}")
    for change, why in [({"width": 640, "height": 480}, "another size"), ({"codec": "hevc"}, "another codec"),
                        ({"fps": 60}, "too many fps"), ({"pix_fmt": "yuv422p"}, "4:2:2"), ({"profile": "High 10"}, "10-bit"),
                        ({"field_order": "tt"}, "interlaced"), ({"sar": "4:3"}, "non-square pixels"),
                        ({"bit_rate": 20_000_000}, "huge bitrate")]:
        ok(not media.can_copy({**ri, **change}, t), f"...but not with {why}")
    t0 = time.monotonic()
    copied = media.convert(ready_mp4, ready_mp4 + ".out", ri, cfg, lambda p: None, threading.Event())
    oi = media.probe(ready_mp4 + ".out", cfg)
    ok(copied and (oi["width"], oi["height"], oi["codec"]) == (800, 600, "h264"), f"copied in {time.monotonic() - t0:.1f} s")
    streams = subprocess.run(["ffprobe", "-v", "error", "-show_entries", "stream=codec_type", "-of", "csv=p=0",
                              ready_mp4 + ".out"], capture_output=True, text=True).stdout.split()
    ok(streams == ["video"], f"the copy has only the video stream: {streams}")
    t["copy_ready"] = False
    ok(not media.can_copy(ri, t), "the setting turns copying off")
    t["copy_ready"] = True

    print("auth")
    ok(req("GET", "/api/status", auth=False)[0] == 401, "API requires sign-in")
    s, _, r = req("GET", "/", auth=False)
    ok(s == 302 and r.headers["Location"] == "/login", "page redirects to /login")
    ok(req("POST", "/api/login", {"password": "nope"}, auth=False)[0] == 401, "wrong password rejected")
    s, _, r = req("POST", "/api/login", {"password": "pw"}, auth=False)
    cookie = r.headers["Set-Cookie"].split(";")[0]
    ok(s == 200 and "HttpOnly" in r.headers["Set-Cookie"], "login sets cookie")
    s, body, r = req("GET", "/")
    ok(s == 200 and b">Clips<" in body and b">Playback<" in body and b">Settings<" in body, "page served, tabs present")
    ok(b"[hidden] { display:none !important; }" in body, "hidden tabs really are hidden (display:grid can't override it)")
    ok(b"color-scheme:dark" in body and b"viewport-fit=cover" in body, "dark theme with native dark controls; phone safe areas")
    ok(b"@keyframes pulse" in body and b"box-shadow:inset" not in body, "the effect on screen pulses with a cheap opacity animation")
    ok(b"Now playing" not in body, "no Now playing section")
    s, _, r2 = req("GET", "/", headers={"If-None-Match": r.headers["ETag"]})
    ok(s == 304, "page is cached with an ETag (304 on reload)")
    ok(req("POST", "/api/knob/next", headers={"X-Requested-With": ""})[0] == 403, "POST without header blocked")
    req("PUT", "/api/effects", {"mode": "fixed", "effect_id": "none"})

    print("upload limits")
    s, j, _ = req("POST", "/api/uploads/check", {"name": "huge.mp4", "size": 50 * 1024 ** 2})
    ok(s == 413 and j["error"]["code"] == "file_too_large", "file over max rejected: " + j["error"]["message"])
    storage.roots[0].min_free = storage.roots[1].min_free = 10 ** 6 * 1024 ** 3
    s, j, _ = req("POST", "/api/uploads/check", {"name": "a.mp4", "size": 1000})
    ok(s == 507 and j["error"]["code"] == "no_space", "no space is explained: " + j["error"]["message"][:90])
    storage.roots[0].min_free = storage.roots[1].min_free = 0

    print("conversion")
    spin2 = os.path.join(tmp, "spin2.gif")
    shutil.copy(gif, spin2)
    for f in (gif, mp4, spin2):
        ok(upload(f)[0] == 201, os.path.basename(f) + " uploaded")
    upload(junk)
    wait(lambda: len(clips()) == 4 and all(c["status"] in ("ready", "failed") for c in clips()), "conversion done")
    cs = {c["name"]: c for c in clips()}
    ok(all(cs[n]["status"] == "ready" for n in ("spin", "wide", "spin2")), "gifs and mp4 converted")
    ok(cs["notes"]["status"] == "failed" and "isn't a video" in cs["notes"]["error"], "junk rejected: " + cs["notes"]["error"][:60])
    ok("/tmp" not in cs["notes"]["error"], "error message doesn't leak temp paths")
    ok(cs["spin"]["root"] == "USB", "new clips fill USB first")
    st = probe(os.path.join(tmp, "usb", "clips", store.get(cs["wide"]["id"])["file"]))
    ok(len(st) == 1 and st[0]["codec_name"] == "h264" and (st[0]["width"], st[0]["height"]) == (800, 600), "output is 800x600 H.264, no audio")
    ok("warning" not in cs["wide"], "no source-size warnings in the clip data")
    ok(cs["spin"]["thumb"] and req("GET", cs["spin"]["thumb"])[0] == 200, "thumbnail served")
    ok(not os.listdir(os.path.join(tmp, "usb", "incoming")), "originals deleted after conversion")
    ok(any(c[0] == "play" for c in player.calls), "first ready clip started playing")
    ok(all(c["selected"] for c in clips()), "every clip is selected by default")
    ids = [c["id"] for c in clips() if c["status"] == "ready"]  # list order: spin, wide, spin2

    print("selection")
    ok(req("PATCH", "/api/clips/" + ids[1], {"selected": False})[0] == 200, "untick one clip")
    ok(not next(c for c in clips() if c["id"] == ids[1])["selected"], "...and it stays unticked")
    ok(req("PUT", "/api/clips/selection", {"selected": False})[0] == 200 and not any(c["selected"] for c in clips()), "deselect all")
    ok(req("PUT", "/api/clips/selection", {"selected": True})[0] == 200 and all(c["selected"] for c in clips()), "select all")
    ok(req("PUT", "/api/clips/selection", {"selected": "yes"})[0] == 400, "bad selection value rejected")

    print("sequential playback")
    first = status()["current_id"]
    ok(first == ids[0] and player.calls[-1][0] in ("play", "effect", "loops", "channel") and
       [c for c in player.calls if c[0] == "play"][-1][2] == 0, "plays the first clip, loops=0 (full length once)")
    order = [first]
    for _ in range(3):
        order.append(step_and_wait(player.fire_end))
    ok(order == [ids[0], ids[1], ids[2], ids[0]], "clip end advances in list order and wraps")
    req("PATCH", "/api/clips/" + ids[1], {"selected": False})
    ok(step_and_wait(player.fire_end) == ids[2] and step_and_wait(player.fire_end) == ids[0], "unticked clip is skipped")
    req("PUT", "/api/clips/selection", {"selected": False})
    n_plays = len([c for c in player.calls if c[0] == "play"])
    player.fire_end()
    wait(lambda: len([c for c in player.calls if c[0] == "play"]) > n_plays, "replay")
    last_play = [c for c in player.calls if c[0] == "play"][-1]
    ok(status()["current_id"] == ids[0] and last_play[2] is None, "nothing ticked: current clip keeps looping instead of going black")
    req("PUT", "/api/clips/selection", {"selected": True})

    print("random playback")
    s, j, _ = req("PUT", "/api/playback", {"mode": "random"})
    ok(s == 200 and j["playback"] == {"mode": "random", "loops": 20, "max_seconds": 60}, "Random starts at 20 loops, 1 minute")
    ok(("loops", 20) in player.calls, "player is told to loop 20 times")
    seq, prev = [], status()["current_id"]
    for _ in range(40):
        cur = step_and_wait(player.fire_end)
        seq.append(cur != prev)
        prev = cur
    ok(all(seq), "random never picks the same clip twice in a row (40 picks)")
    req("PATCH", "/api/clips/" + ids[1], {"selected": False})
    picks = {step_and_wait(player.fire_end) for _ in range(12)}
    ok(ids[1] not in picks and len(picks) == 2, "random only uses ticked clips")
    req("PATCH", "/api/clips/" + ids[1], {"selected": True})
    ok(req("PUT", "/api/playback", {"max_seconds": None})[0] == 400, "Random needs a max play time")
    ok(req("PUT", "/api/playback", {"loops": -1})[0] == 400 and req("PUT", "/api/playback", {"mode": "shuffle"})[0] == 400, "bad playback values rejected")
    s, j, _ = req("PUT", "/api/playback", {"mode": "sequential"})
    ok(j["playback"]["loops"] == 20 and j["playback"]["max_seconds"] == 60, "switching back to Sequential keeps Random's values")
    s, j, _ = req("PUT", "/api/playback", {"mode": "random", "loops": 5, "max_seconds": 2})
    before = status()["current_id"]
    wait(lambda: status()["current_id"] != before, "max play time moved on", 6)
    ok(True, "max play time (2 s) advances to another clip on its own")

    print("one + limits")
    req("PUT", "/api/playback", {"mode": "one"})
    ok(player.loops is None, "One loops forever")
    cur = status()["current_id"]
    player.fire_end()
    time.sleep(0.4)
    ok(status()["current_id"] == cur, "One ignores end-of-clip")
    ok(step_and_wait(lambda: req("POST", "/api/playback/skip")) != cur, "Skip still moves to another clip")
    req("PUT", "/api/playback", {"mode": "sequential", "loops": 0, "max_seconds": 1})
    cur = status()["current_id"]
    wait(lambda: status()["current_id"] != cur, "sequential time limit", 5)
    ok(True, "Sequential with a 1 s limit moves on at 1 s (first limit wins)")
    req("PUT", "/api/playback", {"max_seconds": 2})
    cur = status()["current_id"]
    wait(lambda: status()["current_id"] != cur, "2 s limit", 6)
    cur = status()["current_id"]
    player.fire_start()  # immediately after the change: nothing should differ yet
    time.sleep(1.0)
    player.fire_start()  # the picture came up late (static + loading): the 2 s count from now
    t_fire = time.monotonic()
    time.sleep(1.4)  # past the original deadline (<= 2 s after the change), before the new one
    ok(status()["current_id"] == cur and time.monotonic() - t_fire < 2.0,
       "the time limit counts from when the picture appears")
    wait(lambda: status()["current_id"] != cur, "limit after video-start", 6)
    req("PUT", "/api/playback", {"loops": 0, "max_seconds": None})
    cur = status()["current_id"]
    time.sleep(1.5)
    ok(status()["current_id"] == cur, "no limit: stays until the clip ends")

    print("effects + knob")
    s, j, _ = req("GET", "/api/effects")
    cat = j["catalog"]
    ok(len(cat) == 53 and cat[0]["id"] == "none" and all(c.get("group") for c in cat), "53 effects in groups, None first")
    ok(all((p := os.path.join(os.path.dirname(fxmod.__file__), "..", "render", "shaders", c["id"] + ".frag")) and os.path.exists(p) for c in cat)
       or not os.path.isdir(os.path.join(os.path.dirname(fxmod.__file__), "..", "render")), "every effect has a renderer shader")
    s, j, _ = req("PUT", "/api/effects", {"mode": "sequential"})
    ok(s == 200 and j.get("mode", "sequential") == "sequential" and req("PUT", "/api/effects", {"mode": "sideways"})[0] == 400, "Sequential effect mode accepted; unknown modes rejected")
    req("PUT", "/api/effects", {"mode": "fixed", "effect_id": "none"})
    ok(len(j["knob_effects"]) == 13 and j["knob_effects"][:2] == ["none", "crt"] and not {"rotate180", "kaleidoscope", "psychedelic"} & set(j["knob_effects"]), "13 knob positions: None, Curved CRT first; no rotate 180, kaleidoscope or psychedelic")
    ok(sorted(c["knob"] for c in cat if c["knob"]) == list(range(1, 14)), "knob positions numbered 1-13")
    ok(any(e["cost"] == "heavy" for e in cat), "heavy effects flagged")
    s, j, _ = req("PUT", "/api/effects", {"mode": "fixed", "effect_id": "bw"})
    wait(lambda: player.effect == "bw", "bw effect applied")
    req("PUT", "/api/effects", {"effect_id": "none"})
    wait(lambda: player.effect == "none", "None effect applied")
    ok(req("PUT", "/api/effects", {"mode": "none"})[0] == 400, "no separate None mode")
    ok(req("PUT", "/api/effects", {"effect_id": "blur"})[0] == 400, "blur not available")
    ok(req("PUT", "/api/effects", {"randomizer": {"duration": {"mode": "range", "min": 9, "max": 2}}})[0] == 400, "min>max rejected")
    req("PUT", "/api/effects", {"mode": "fixed", "effect_id": "none"})
    knob = j["knob_effects"] if False else req("GET", "/api/effects")[1]["knob_effects"]
    req("POST", "/api/knob/next")
    s = req("GET", "/api/effects")[1]
    ok(s["mode"] == "fixed" and s["effect_id"] == knob[1] and s["knob_pos"] == 1, "knob next in One mode: " + s["effect_id"])
    wait(lambda: player.effect == knob[1], "knob effect shown on screen")
    req("POST", "/api/knob/prev"); req("POST", "/api/knob/prev")
    ok(req("GET", "/api/effects")[1]["effect_id"] == knob[12], "knob wraps from position 1 to 13")
    for _ in range(13):
        req("POST", "/api/knob/next")
    ok(req("GET", "/api/effects")[1]["effect_id"] == knob[12], "13 clicks go once around the dial")
    req("PUT", "/api/effects", {"mode": "random"})
    req("POST", "/api/knob/next")
    s = req("GET", "/api/effects")[1]
    ok(s["mode"] == "fixed" and s["effect_id"] == knob[0], "knob in Random mode switches to One effect at the knob position")
    req("PUT", "/api/effects", {"mode": "fixed", "effect_id": knob[5]})
    req("POST", "/api/knob/next")
    ok(req("GET", "/api/effects")[1]["effect_id"] == knob[6], f"picking an effect in the UI moves the knob there ({knob[5]} -> next is {knob[6]})")
    n0 = len([c for c in player.calls if c[0] == "effect"])
    req("PUT", "/api/effects", {"mode": "random", "randomizer": {"duration": {"mode": "fixed", "fixed": 1}}})
    time.sleep(4.5)
    n1 = len([c for c in player.calls if c[0] == "effect"])
    ok(n1 - n0 >= 2, f"randomizer rolls effects over time ({n1 - n0} changes)")
    req("PUT", "/api/effects", {"mode": "fixed", "effect_id": "none", "randomizer": {"duration": {"mode": "range", "min": 2, "max": 20}}})

    print("effects race (change during a slow switch)")
    import tempfile as _t
    st2 = Store(os.path.join(_t.mkdtemp(), "db.json"))
    applied = []

    def slow_apply(effect):
        time.sleep(0.4)
        applied.append(effect)

    eng = fxmod.EffectEngine(st2, lambda: (False, "clip"), slow_apply)
    eng.start()
    eng.update({"mode": "fixed", "effect_id": "bw"})
    time.sleep(0.15)
    eng.update({"effect_id": "sepia"})
    wait(lambda: applied and applied[-1] == "sepia", "last change wins", 5)
    ok(True, "a change made mid-switch is not lost")
    eng.stop()

    print("effects on a slow screen")
    st3 = Store(os.path.join(_t.mkdtemp(), "db.json"))
    spans = []

    def slow_apply2(path):
        t0 = time.monotonic()
        time.sleep(0.5)
        spans.append((t0, time.monotonic()))

    eng2 = fxmod.EffectEngine(st3, lambda: (False, "clip"), slow_apply2)
    eng2.start()
    eng2.update({"mode": "random", "randomizer": {"duration": {"mode": "fixed", "fixed": 1}}})
    wait(lambda: len(spans) >= 4, "four random switches", 15)
    # the first span is the engine's startup roll, before update() applied the 1 s setting
    gaps = [spans[i + 1][0] - spans[i][1] for i in range(1, len(spans) - 1)]
    ok(gaps and all(g >= 0.9 for g in gaps), "random dwell is timed from when the screen switched, not before (gaps %s s)" % [round(g, 2) for g in gaps])
    eng2.stop()

    seen = []
    eng6 = fxmod.EffectEngine(Store(os.path.join(_t.mkdtemp(), "db.json")), lambda: (False, "clip"),
                              seen.append)
    eng6.update({"mode": "fixed", "effect_id": "sepia"})
    eng6.update({"mode": "sequential", "randomizer": {"duration": {"mode": "fixed", "fixed": 1}}})
    eng6.start()
    wait(lambda: len(seen) >= 3, "three sequential switches", 8)
    eng6.stop()
    i = fxmod.IDS.index("sepia")
    ok(seen[:3] == [fxmod.IDS[(i + k) % len(fxmod.IDS)] for k in (1, 2, 3)], "Sequential steps through effects in list order after the chosen one: %s" % seen[:3])

    flaky = {"n": 0}

    def sometimes(path):
        flaky["n"] += 1
        if flaky["n"] < 3:
            raise PlayerError("player: property unavailable")

    eng4 = fxmod.EffectEngine(Store(os.path.join(_t.mkdtemp(), "db.json")), lambda: (False, "clip"), sometimes)
    eng4.retry_after = 0.2
    eng4.update({"mode": "fixed", "effect_id": "bw"})
    eng4.start()
    wait(lambda: flaky["n"] >= 3 and eng4.settings()["apply_error"] is None, "recovers after hard errors", 5)
    ok(True, "a hard failure is retried after a pause, then the warning clears")
    eng4.stop()
    idle = []
    eng5 = fxmod.EffectEngine(Store(os.path.join(_t.mkdtemp(), "db.json")), lambda: (False, None), lambda p: idle.append(p))
    eng5.start(); time.sleep(0.3)
    ok(all(x == "none" for x in idle), "no effects are rolled while nothing is playing")
    eng5.stop()

    print("background work + renderer link")
    lp = lowprio(["echo", "hi"])
    ok((os.path.basename(lp[0]) == "nice" and lp[1:3] == ["-n", "19"]) or not __import__("shutil").which("nice"), "conversions and downloads run at the lowest priority")
    ok(lowprio(["definitely-not-installed-xyz"]) == ["definitely-not-installed-xyz"], "missing programs still report 'not installed'")
    props = {"version": "tube-render 9.9", "path": "/x.mp4", "estimated-vf-fps": 30.0, "frame-drop-count": 0,
             "width": 800, "height": 600}
    seen = []
    sock_path = os.path.join(tmp, "fake-render.sock")
    mute_path = os.path.join(tmp, "mute-render.sock")

    def serve(path, answer):
        srv = _socket.socket(_socket.AF_UNIX, _socket.SOCK_STREAM)
        srv.bind(path); srv.listen(5)

        def conn(c):
            buf = b""
            while True:
                d = c.recv(65536)
                if not d:
                    return
                buf += d
                while b"\n" in buf and answer:
                    line, buf = buf.split(b"\n", 1)
                    m = json.loads(line); cmd = m["command"]
                    if cmd[0] == "get_property":
                        ok_ = cmd[1] in props
                        reply = {"request_id": m["request_id"], "error": "success" if ok_ else "property unavailable", "data": props.get(cmd[1])}
                    else:
                        seen.append(cmd)
                        reply = {"request_id": m["request_id"], "error": "success", "data": None}
                    c.sendall(json.dumps(reply).encode() + b"\n")

        def loop():
            while True:
                c, _ = srv.accept()
                threading.Thread(target=conn, args=(c,), daemon=True).start()
        threading.Thread(target=loop, daemon=True).start()

    serve(sock_path, True)
    serve(mute_path, False)
    t0 = time.time()
    try:
        ipc_command(mute_path, ["get_property", "x"], 0.4)
        timed_out = False
    except PlayerTimeout:
        timed_out = True
    ok(timed_out and time.time() - t0 < 2, "an unresponsive renderer gives a clear timeout")
    lines = []
    rc = diagnose.run({"player": {"socket": sock_path}, "data_dir": os.path.join(tmp, "data")}, out=lines.append, settle=0.02, force=True)
    text = "\n".join(lines)
    ok(rc == 0 and all(i in text for i in fxmod.IDS) and "tube-render 9.9" in text, "diagnose tool lists every effect against a (fake) renderer")
    ok(len([c for c in seen if c[0] == "set_property" and c[1] == "effect"]) >= len(fxmod.IDS), "...switching to each one")
    ok(diagnose.run({"player": {"socket": sock_path}, "data_dir": os.path.join(tmp, "data")}, out=lambda *_: None, settle=0.01) in (0, 2), "diagnose is safe to run without --force")

    print("sleep / wake")
    req("PUT", "/api/playback", {"mode": "random", "loops": 3, "max_seconds": 30})
    req("PUT", "/api/effects", {"mode": "sequential", "randomizer": {"duration": {"mode": "fixed", "fixed": 7}}})
    ok(Store(store.path).state()["effect"]["mode"] == "sequential", "Sequential effects survive a restart (reloaded from disk)")
    req("POST", "/api/power", {"state": "sleep"})
    ok(status()["asleep"], "sleep")
    ok(player.calls[-1] == ("power", False) or ("power", False) in player.calls[-3:], "sleep switches the screen's signal off")
    req("PUT", "/api/effects", {"mode": "fixed", "effect_id": "bw"})
    before = req("GET", "/api/effects")[1]["knob_pos"]
    n = len(player.calls)
    t_wake = time.time()
    req("POST", "/api/knob/next"); time.sleep(0.3)
    s = req("GET", "/api/effects")[1]
    ok(not status()["asleep"] and s["knob_pos"] == before, "knob turn wakes without changing the effect")
    pb = req("GET", "/api/playback")[1]["playback"]
    ok(pb.get("mode") == "sequential" and pb.get("loops") == 0 and pb.get("max_seconds") is None,
       "switching on resets clips to Sequential with no limits: " + str(pb))
    ok(s["mode"] == "random" and s["randomizer"]["duration"]["mode"] == "range"
       and (s["randomizer"]["duration"]["min"], s["randomizer"]["duration"]["max"]) == (2, 20),
       "...and effects to Random every 2-20 s")
    ok(s["effect_id"] == "bw", "...keeping the chosen effect and knob position")
    ok(("power", True) in player.calls[n:], "waking switches the signal back on")
    wait(lambda: player.file is not None, "playback resumes on wake")
    ok(time.time() - t_wake >= cfg["screen"]["wake_delay_s"] - 0.1, "the picture waits for the screen to find the signal")
    ok(not [c for c in player.calls[n:] if c[0] == "channel"], "no static for the first clip after waking")

    print("old-TV touches")
    n = len(player.calls)
    req("POST", "/api/knob/next")
    pos = req("GET", "/api/effects")[1]["knob_pos"]
    ok(("channel", cfg["screen"]["static_ms"], f"CH {pos + 1:02d}") in player.calls[n:], f"knob: static burst and CH {pos + 1:02d} label")
    n = len(player.calls)
    req("POST", "/api/playback/skip")
    wait(lambda: any(c[0] == "play" for c in player.calls[n:]), "skip plays the next clip")
    calls = player.calls[n:]
    chan = [i for i, c in enumerate(calls) if c[0] == "channel"]
    play_i = next(i for i, c in enumerate(calls) if c[0] == "play")
    ok(chan and chan[0] < play_i and calls[chan[0]][1] == cfg["screen"]["static_ms"], "static between clips, sent before the clip")
    n = len(player.calls)
    ok(req("POST", "/api/screen/preview", {"zoom": 0.9, "corner": 0.1})[0] == 200, "fit preview accepted")
    fit = [c for c in player.calls[n:] if c[0] == "fit"]
    ok(fit and fit[-1][1]["zoom"] == 0.9 and fit[-1][1]["stretch"] == 1.0, "preview keeps the saved values it doesn't change")
    ok(cfg["screen"]["zoom"] == 1.0, "...and saves nothing")
    ok(req("POST", "/api/screen/preview", {"zoom": "big"})[0] == 400, "bad preview rejected")
    n = len(player.calls)
    ok(req("PUT", "/api/settings", {"changes": {"screen.corner": 0.08}})[0] == 200, "save a fit setting")
    ok(any(c[0] == "screen" and c[1]["corner"] == 0.08 for c in player.calls[n:]), "saved fit goes to the screen at once")
    ok(req("PUT", "/api/settings", {"changes": {"screen.zoom": 5}})[0] == 400, "out-of-range fit rejected")
    req("DELETE", "/api/settings/screen.corner")
    from datetime import datetime as _dt
    n = len(player.calls)
    ok(controller.clock_tick(_dt(2026, 11, 26, 20, 5)) == "8:05 PM" and ("clock", "8:05 PM", 10) in player.calls[n:],
       "VCR clock: 8:05 PM shown for 10 s")
    ok(controller.clock_tick(_dt(2026, 11, 27, 0, 0)) == "12:00 AM" and controller.clock_tick(_dt(2026, 11, 27, 12, 30)) == "12:30 PM",
       "VCR clock: midnight and noon read 12:00 AM / 12:30 PM")
    ok(controller.clock_tick(_dt(1970, 1, 1, 0, 5)) is None, "no clock before the time has synced")
    cfg["screen"]["clock"] = False
    ok(controller.clock_tick(_dt(2026, 11, 26, 20, 10)) is None, "no clock when it's switched off")
    cfg["screen"]["clock"] = True
    ok(controller.CLOCK_EVERY_S == 300 and controller.CLOCK_SHOW_S == 10, "every 5 minutes, for 10 seconds")

    print("youtube")
    ok(req("POST", "/api/clips/youtube", {"url": "https://example.com/watch?v=x"})[0] == 400, "non-YouTube URL rejected")
    s, j, _ = req("POST", "/api/clips/youtube", {"url": "https://www.youtube.com/watch?v=BAD"})
    ok(s == 502 and "unavailable" in j["error"]["message"], "yt-dlp failure surfaced: " + j["error"]["message"][:60])
    ok(req("POST", "/api/clips/youtube", {"url": "https://youtu.be/abcdefghijk"})[0] == 201, "youtube clip added")
    yt = next(c for c in clips() if c["type"] == "youtube")
    ok(yt["name"] == "Fake Video" and yt["available"] and yt["selected"], "shows as a selected clip with the video title")
    ok(req("POST", "/api/clips/youtube", {"url": "https://youtu.be/abcdefghijk"})[0] == 409, "duplicate rejected")
    req("POST", "/api/clips/" + yt["id"] + "/play")
    wait(lambda: player.file and "abcdefghijk" in player.file, "youtube cached then played")
    ok(player.file.startswith(os.path.join(tmp, "usb", "cache")), "cache lives on the first available drive")
    ok(req("GET", "/api/storage")[1]["cache"]["cap"] <= 5 * 1024 ** 3, "cache capped at 5 GB")

    print("a copied clip that won't play gets converted")
    s, j = upload(ready_mp4)
    rid = j.get("clip_id") if s == 201 else None
    wait(lambda: any(c["id"] == rid and c["status"] == "ready" for c in clips()), "ready clip copied")
    ok(store.get(rid).get("copied") is True, "an 800x600 upload is copied")
    ok(library.reconvert(rid) and store.get(rid)["status"] == "queued", "a failed copy is queued for converting")
    wait(lambda: any(c["id"] == rid and c["status"] == "ready" for c in clips()), "reconverted", timeout=300)
    ok(store.get(rid).get("copied") is False and os.path.exists(library.clip_path(store.get(rid))), "...and converted, not copied")
    ok(not library.reconvert(rid), "...only once, so a bad file can't loop")
    req("DELETE", "/api/clips/" + rid)

    print("cancel")
    for i in range(3):
        shutil.copy(big, os.path.join(tmp, f"long{i}.mp4"))
    cfg["transcode"]["video_args"] = ["-c:v", "libx264", "-preset", "veryslow", "-crf", "18"]
    cfg["max_upload_gb"] = 1
    before = len(clips())
    for i in range(3):
        ok(upload(os.path.join(tmp, f"long{i}.mp4"))[0] == 201, f"long{i} queued")
    wait(lambda: any(c["status"] == "processing" for c in clips()), "one clip converting")
    states = sorted(c["status"] for c in clips() if c["name"].startswith("long"))
    ok(states == ["processing", "queued", "queued"], "only one conversion runs at a time: " + str(states))
    wait(lambda: any((c.get("progress") or {}).get("copy") is False for c in clips()), "the panel is told a 720p clip is being converted, not copied")
    ok(all((c.get("progress") or {}).get("copy") is None for c in clips() if c["status"] == "queued"), "waiting clips aren't labelled yet")
    waiting = next(c for c in clips() if c["status"] == "queued")
    ok(req("DELETE", "/api/clips/" + waiting["id"])[0] == 200 and all(c["id"] != waiting["id"] for c in clips()), "cancel a waiting clip")
    ok(req("DELETE", "/api/jobs")[1]["canceled"] >= 1, "cancel all")
    wait(lambda: len(clips()) == before, "running + remaining waiting clips removed")
    ok(not os.listdir(os.path.join(tmp, "usb", "incoming")), "no leftovers in incoming")
    ok(not [f for f in os.listdir(os.path.join(tmp, "usb", "clips")) if f.endswith(".part")], "no partial output left")

    print("delete")
    cur = status()["current_id"]
    ok(req("DELETE", "/api/clips/" + cur)[0] == 200, "delete current clip")
    time.sleep(0.4)
    nxt = status()["current_id"]
    ok(nxt and nxt != cur, "playback moves to another clip")
    ok(req("DELETE", "/api/clips/" + cur)[0] == 404, "deleting twice is a clean 404")
    req("PUT", "/api/clips/order", {"ids": list(reversed([c["id"] for c in clips()]))})
    ok(req("PATCH", "/api/clips/" + nxt, {"name": "Renamed"})[0] == 200 and any(c["name"] == "Renamed" for c in clips()), "reorder + rename")

    print("storage + recovery")
    rep = req("GET", "/api/storage")[1]
    ok(rep["roots"][0]["name"] == "USB" and rep["roots"][0]["available"], "storage report")
    s2 = Storage({"storage": [{"name": "USB", "path": os.path.join(tmp, "nousb"), "mount_point": "/definitely/not/mounted"},
                              {"name": "SD", "path": os.path.join(tmp, "sd2"), "min_free_gb": 0}]})
    ok(s2.reserve(1000, 0).root.name == "SD", "unmounted USB is skipped, falls back to SD")
    store.add({"id": "dead000000", "name": "x", "type": "file", "status": "processing", "root": "USB", "file": "x.mp4"})
    open(os.path.join(tmp, "usb", "incoming", "stale.upload"), "w").write("x")
    library.recover()
    ok(store.get("dead000000")["status"] == "failed" and not os.listdir(os.path.join(tmp, "usb", "incoming")), "interrupted conversions recovered after a power cut")
    store.delete("dead000000")

    print("settings")
    s, j, _ = req("GET", "/api/settings")
    by = {x["key"]: x for x in j["settings"]}
    ok(s == 200 and 25 <= len(j["settings"]) <= 34, f"{len(j['settings'])} meaningful settings listed")
    ok(not any(x["locked"] for x in j["settings"]) and "display.off_command" not in by and "transcode.video_args" not in by,
       "locked (command-running) settings aren't shown")
    ok("bind" not in by and "player.type" not in by and "thumbnail.width" not in by, "settings that aren't worth changing aren't shown")
    ok("max_upload_gb" in by and "cache.max_gb" in by and "knob.invert" in by and "transcode.fit" in by, "the useful ones are")
    ok(req("PUT", "/api/settings", {"changes": {"display.off_command": "rm -rf /"}})[0] == 403, "locked setting can't be changed from the UI")
    s, j, _ = req("PUT", "/api/settings", {"changes": {"max_upload_gb": 12, "knob.invert": True, "transcode.fit": "fit"}})
    ok(s == 200 and cfg["max_upload_gb"] == 12 and cfg["knob"]["invert"] is True and cfg["transcode"]["fit"] == "fit", "changes apply live")
    ok(json.load(open(cfg["_overrides_path"])) == {"max_upload_gb": 12, "knob.invert": True, "transcode.fit": "fit"}, "saved to settings.json, config file untouched")
    ok(json.load(open(cfg_path))["max_upload_gb"] == 0.01, "the config file itself is never rewritten")
    by = {x["key"]: x for x in j["settings"]}
    ok(by["max_upload_gb"]["overridden"] and by["max_upload_gb"]["file_value"] == 0.01, "overridden values show the file value")
    ok(config.load(cfg_path)["max_upload_gb"] == 12, "changes survive a restart")
    ok(req("PUT", "/api/settings", {"changes": {"port": 0}})[0] == 400, "out-of-range value rejected")
    ok(req("PUT", "/api/settings", {"changes": {"transcode.fit": "zoom"}})[0] == 400, "bad choice rejected")
    ok(req("PUT", "/api/settings", {"changes": {"nope": 1}})[0] == 400, "unknown setting rejected")
    ok(req("PUT", "/api/settings", {"changes": {"max_upload_gb": "lots"}})[0] == 400, "wrong type rejected")
    s, j, _ = req("PUT", "/api/settings", {"changes": {"port": 8081}})
    ok(j["restart_pending"] == ["port"], "restart-only settings are flagged")
    s, j, _ = req("DELETE", "/api/settings/port")
    ok(cfg["port"] == PORT and "port" not in cfg["_overrides"], "reset restores the config file value")
    drives = [{"name": "SD", "path": os.path.join(tmp, "sd"), "min_free_gb": 2}]
    s, j, _ = req("PUT", "/api/settings", {"changes": {"storage": drives}})
    ok(s == 400 and "USB" in j["error"]["message"], "can't drop a drive that holds clips: " + j["error"]["message"][:70])
    ok(req("PUT", "/api/settings", {"changes": {"storage": [{"name": "USB", "path": "relative", "min_free_gb": 0}]}})[0] == 400, "drive folder must be a full path")
    cfg["allow_advanced_settings"] = True
    marker = os.path.join(tmp, "display-off.marker")
    ok(req("PUT", "/api/settings", {"changes": {"display.off_command": "touch " + marker, "transcode.video_args": ["-c:v", " ", "libx264"]}})[0] == 200, "advanced settings editable once unlocked in the config")
    ok("display.off_command" in {x["key"] for x in req("GET", "/api/settings")[1]["settings"]}, "...and shown once unlocked")
    ok(cfg["transcode"]["video_args"] == ["-c:v", "libx264"], "line lists are trimmed")
    req("POST", "/api/power", {"state": "sleep"})
    ok(os.path.exists(marker), "edited display command runs on sleep")
    req("POST", "/api/power", {"state": "wake"})
    cfg["allow_advanced_settings"] = False

    print("password")
    ok(req("POST", "/api/password", {"current": "wrong", "new": "newsecret"})[0] == 401, "wrong current password refused")
    ok(req("POST", "/api/password", {"current": "pw", "new": "abc"})[0] == 400, "short password refused")
    old_cookie = cookie
    s, _, r = req("POST", "/api/password", {"current": "pw", "new": "newsecret"})
    cookie = r.headers["Set-Cookie"].split(";")[0]
    ok(s == 200 and req("GET", "/api/status")[0] == 200, "this device stays signed in")
    cookie, keep = old_cookie, cookie
    ok(req("GET", "/api/status")[0] == 401, "other devices are signed out")
    cookie = keep
    ok(req("POST", "/api/login", {"password": "newsecret"}, auth=False)[0] == 200, "new password works")
    ok(json.load(open(cfg["_overrides_path"]))["password"] == "newsecret" and (os.stat(cfg["_overrides_path"]).st_mode & 0o077) == 0, "stored privately in settings.json")
    import tube.server as ts
    killed = []
    real_kill = ts.os.kill
    ts.os.kill = lambda pid, sig: killed.append(sig)
    ok(req("POST", "/api/restart")[0] == 200, "restart endpoint answers")
    time.sleep(0.8)
    ts.os.kill = real_kill
    ok(len(killed) == 1, "restart asks the service to exit so systemd relaunches it")

    print("schedule")
    s, j, _ = req("GET", "/api/schedule")
    ok(all(v["wake"] == "20:00" for v in j["schedule"].values())
       and [j["schedule"][d]["sleep"] for d in ("mon", "thu", "fri", "sun")] == ["21:00", "21:00", "00:00", "00:00"]
       and "timezone" in j["clock"], "default schedule: on 20:00 daily, off 21:00 Mon-Thu and midnight Fri-Sun; clock info shown")
    ok(req("PUT", "/api/schedule", {"days": {"mon": {"wake": "07:30", "sleep": "23:00"}}})[0] == 200, "set one day")
    ok(req("PUT", "/api/schedule", {"days": {"mon": {"wake": "25:00"}}})[0] == 400, "bad time rejected")
    ok(req("PUT", "/api/schedule", {"days": {"mon": {"wake": "23:00"}}})[0] == 400, "wake and sleep can't match")
    ok(req("PUT", "/api/schedule", {"days": {"funday": {"wake": "07:30"}}})[0] == 400, "unknown day rejected")
    s, j, _ = req("PUT", "/api/schedule", {"all": {"wake": "08:00", "sleep": "22:00"}})
    ok(all(v == {"wake": "08:00", "sleep": "22:00"} for v in j["schedule"].values()), "all days at once")
    s, j, _ = req("PUT", "/api/schedule", {"days": {"wed": {"wake": None}, "sun": {"wake": None, "sleep": None}}})
    ok(j["schedule"]["wed"] == {"wake": None, "sleep": "22:00"} and j["schedule"]["sun"] == {"wake": None, "sleep": None}, "None for a single day or a single time")

    class FakeCtl:
        def __init__(self):
            self.log = []

        def sleep(self):
            self.log.append("sleep")

        def wake(self):
            self.log.append("wake")

    def mk(dt, synced=True):
        c = FakeCtl()
        t = {"t": dt}
        return Scheduler(store, c, now=lambda: t["t"], synced=lambda: synced), c, t

    sc, ctl, t = mk(datetime(2026, 11, 24, 12, 0))          # Tuesday noon
    sc.tick()
    ok(ctl.log == ["wake"], "booting mid-day applies the latest event (wake at 08:00)")
    t["t"] = datetime(2026, 11, 24, 21, 59); sc.tick()
    ok(ctl.log == ["wake"], "nothing happens before the sleep time")
    t["t"] = datetime(2026, 11, 24, 22, 0, 20); sc.tick()
    ok(ctl.log == ["wake", "sleep"], "sleeps at 22:00")
    sc2, ctl2, _ = mk(datetime(2026, 11, 25, 3, 0)); sc2.tick()
    ok(ctl2.log == ["sleep"], "booting at 03:00 comes up asleep (last event was last night's sleep)")
    sc3, ctl3, t3 = mk(datetime(2026, 11, 25, 7, 59)); sc3.tick()
    t3["t"] = datetime(2026, 11, 25, 8, 1); sc3.tick()
    ok(ctl3.log == ["sleep"], "Wednesday has no wake time, so 08:00 does nothing")
    t3["t"] = datetime(2026, 11, 25, 22, 1); sc3.tick()
    ok(ctl3.log == ["sleep", "sleep"], "Wednesday still sleeps at 22:00")
    sc4, ctl4, _ = mk(datetime(2026, 11, 29, 12, 0)); sc4.tick()    # Sunday: none/none
    ok(ctl4.log == ["sleep"], "a day with None/None carries the previous night's state")
    sc5, ctl5, _ = mk(datetime(2026, 11, 24, 12, 0), synced=False); sc5.tick()
    ok(ctl5.log == [], "schedule waits until the clock is synced")
    # Overnight: a sleep time earlier than the wake time is the next morning.
    req("PUT", "/api/schedule", {"days": {"fri": {"wake": "20:00", "sleep": "00:00"}, "sat": {"wake": None, "sleep": None}}})
    sc7, ctl7, t7 = mk(datetime(2026, 11, 27, 19, 0)); sc7.tick()      # Friday 19:00; Thursday slept at 22:00
    t7["t"] = datetime(2026, 11, 27, 20, 0, 5); sc7.tick()
    t7["t"] = datetime(2026, 11, 27, 23, 59); sc7.tick()
    ok(ctl7.log == ["sleep", "wake"], "Friday wakes at 20:00 and is still awake at 23:59")
    t7["t"] = datetime(2026, 11, 28, 0, 0, 10); sc7.tick()
    ok(ctl7.log == ["sleep", "wake", "sleep"], "Friday's 00:00 sleep happens at midnight that night")
    sc8, ctl8, _ = mk(datetime(2026, 11, 28, 0, 30)); sc8.tick()
    ok(ctl8.log == ["sleep"], "booting at 00:30 on Saturday comes up asleep (Friday's overnight sleep)")
    req("PUT", "/api/schedule", {"all": {"wake": None, "sleep": None}})
    sc6, ctl6, _ = mk(datetime(2026, 11, 24, 12, 0)); sc6.tick()
    ok(ctl6.log == [], "None every day: the schedule never fires")

    print(f"\nALL {passed} CHECKS PASSED")
finally:
    srv.shutdown()
    shutil.rmtree(tmp, ignore_errors=True)
