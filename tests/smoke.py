"""End-to-end smoke test: the real HTTP server, real ffmpeg, a fake yt-dlp and a mock player.

Run:  python3 tests/smoke.py   (Linux; on a Pi, set TMPDIR to the USB drive since /tmp is in RAM)
"""
from __future__ import annotations

import json
import os
import shutil
import socket
import stat
import subprocess
import sys
import tempfile
import threading
import time
import urllib.error
import urllib.request
from datetime import datetime

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import tube.server as server_mod  # noqa: E402
from tube import config, diagnose, media, youtube  # noqa: E402
from tube import effects as fx  # noqa: E402
from tube.controller import Controller  # noqa: E402
from tube.knob import Knob  # noqa: E402
from tube.library import Library  # noqa: E402
from tube.player import PlayerError, PlayerTimeout, ipc_command, make_player  # noqa: E402
from tube.schedule import Scheduler  # noqa: E402
from tube.server import App, make_server  # noqa: E402
from tube.settings import Settings  # noqa: E402
from tube.storage import Storage  # noqa: E402
from tube.store import Store  # noqa: E402
from tube.util import TubeError, lowprio  # noqa: E402

PORT = 18080
BASE = f"http://127.0.0.1:{PORT}"
# A Pi converts with its hardware encoder (like the real config) and needs far longer waits.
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


def wait(cond, label, timeout=60):
    end = time.time() + timeout * SLOW
    while time.time() < end:
        if cond():
            return
        time.sleep(0.1)
    print("TIMEOUT:", label)
    sys.exit(1)


def eventually(cond, label, timeout=60):
    wait(cond, label, timeout)
    ok(True, label)


def ff(*args):
    subprocess.run(["ffmpeg", "-nostdin", "-y", "-loglevel", "error", *args], check=True)


def path_in(*parts):
    return os.path.join(tmp, *parts)


# ---- fixtures --------------------------------------------------------------
gif, mp4, big, ready_mp4, junk = (path_in(n) for n in ("spin.gif", "wide.mp4", "long.mp4", "ready.mp4", "notes.txt"))
ff("-f", "lavfi", "-i", "testsrc=duration=2:size=320x240:rate=10", gif)
ff("-f", "lavfi", "-i", "testsrc=duration=3:size=1280x720:rate=30", "-c:v", "libx264", "-pix_fmt", "yuv420p", mp4)
ff("-f", "lavfi", "-i", "testsrc2=duration=40:size=1280x720:rate=30", "-c:v", "libx264", "-preset", "ultrafast", big)
ff("-f", "lavfi", "-i", "testsrc=duration=2:size=800x600:rate=25", "-f", "lavfi", "-i", "sine=duration=2",
   "-c:v", "libx264", "-preset", "ultrafast", "-pix_fmt", "yuv420p", "-c:a", "aac", "-shortest", ready_mp4)
open(junk, "w").write("this is not a video")

fake_ytdlp = path_in("fake-yt-dlp")
with open(fake_ytdlp, "w") as f:
    f.write(f"""#!/usr/bin/env python3
import json, shutil, sys
a = sys.argv[1:]
if "--dump-single-json" in a:
    if a[-1].endswith("BAD"):
        sys.stderr.write("ERROR: Video unavailable\\n"); sys.exit(1)
    print(json.dumps({{"id": "abcdefghijk", "title": "Fake Video", "duration": 5, "thumbnail": None}}))
else:
    shutil.copy({mp4!r}, a[a.index("-o") + 1].replace("%(ext)s", "mp4"))
""")
os.chmod(fake_ytdlp, os.stat(fake_ytdlp).st_mode | stat.S_IEXEC)

# ---- the app -----------------------------------------------------------------
cfg_path = path_in("config.json")
file_cfg = {"bind": "127.0.0.1", "port": PORT, "password": "pw", "data_dir": path_in("data"), "max_upload_gb": 0.01,
            "storage": [{"name": "USB", "path": path_in("usb"), "min_free_gb": 0},
                        {"name": "SD", "path": path_in("sd"), "min_free_gb": 0}],
            "player": {"type": "mock"}, "youtube": {"yt_dlp": fake_ytdlp}}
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
scheduler = Scheduler(store, controller, now=lambda: datetime(2026, 11, 24, 12, 0), synced=lambda: True)
settings = Settings(cfg, store, on_change=controller.on_settings_changed)
controller.start()
app = App(cfg, store, storage, library, controller, settings, scheduler)
settings.on_password_change = app.refresh_key
server = make_server(app)
threading.Thread(target=server.serve_forever, daemon=True).start()
cookie = ""


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *a, **k):
        return None


def req(method, path, body=None, raw=None, headers=None, auth=True):
    """(status, JSON or bytes, response)."""
    h = {"X-Requested-With": "tube"} if auth else {}
    if cookie and auth:
        h["Cookie"] = cookie
    data = raw
    if body is not None:
        data = json.dumps(body).encode()
        h["Content-Type"] = "application/json"
    h.update(headers or {})
    r = urllib.request.Request(BASE + path, data=data, method=method, headers=h)
    try:
        with urllib.request.build_opener(_NoRedirect).open(r, timeout=30) as resp:
            out = resp.read()
            is_json = resp.headers.get("Content-Type", "").startswith("application/json")
            return resp.status, (json.loads(out) if is_json else out), resp
    except urllib.error.HTTPError as e:
        out = e.read()
        try:
            return e.code, json.loads(out), e
        except ValueError:
            return e.code, out, e


def code(method, path, body=None):
    return req(method, path, body)[0]


def upload(path):
    s, j, _ = req("POST", "/api/uploads/check", {"name": os.path.basename(path), "size": os.path.getsize(path)})
    if s != 200:
        return s, j
    with open(path, "rb") as f:
        s, j, _ = req("PUT", "/api/uploads/" + j["upload_id"], raw=f.read())
    return s, j


def clips():
    return req("GET", "/api/clips")[1]["clips"]


def status():
    return req("GET", "/api/status")[1]


def effects_state():
    return req("GET", "/api/effects")[1]


def calls(kind, since=0):
    return [c for c in player.calls[since:] if c[0] == kind]


def step_and_wait(trigger):
    """Triggers a clip change, waits until the player was told to play something else, returns the new clip."""
    before = player.file
    trigger()
    wait(lambda: player.file != before, "clip changed")
    return status()["current_id"]


def engine(apply, playing=True):
    """A throwaway effect engine with its own store."""
    return fx.EffectEngine(Store(os.path.join(tempfile.mkdtemp(), "db.json")),
                           lambda: (False, "clip" if playing else None), apply)


try:
    print("defaults")
    st = store.state()
    ok(config.DEFAULTS["cache"]["max_gb"] == 5.0, "YouTube cache defaults to 5 GB")
    ok(st["effect"]["mode"] == "random" and st["randomizer"]["duration"] == {"mode": "range", "fixed": 10, "min": 2, "max": 20},
       "effects default to Random, 2-20 s")
    ok(st["playback"] == {"mode": "sequential", "loops": 0, "max_seconds": None}, "playback defaults to Sequential, full length")
    vf = media.build_vf({"fps": 30}, cfg["transcode"])
    ok(config.DEFAULTS["transcode"]["fit"] == "stretch" and "pad=" not in vf and "scale=800:600:flags" in vf,
       "conversion stretches to 800x600 by default (no black bars)")

    print("ready clips are copied, not converted")
    t = cfg["transcode"]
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
    kinds = subprocess.run(["ffprobe", "-v", "error", "-show_entries", "stream=codec_type", "-of", "csv=p=0",
                            ready_mp4 + ".out"], capture_output=True, text=True).stdout.split()
    ok(kinds == ["video"], f"the copy has only the video stream: {kinds}")
    t["copy_ready"] = False
    ok(not media.can_copy(ri, t), "the setting turns copying off")
    t["copy_ready"] = True

    print("security")
    sneaky = path_in("sneaky.avi")
    open(sneaky, "w").write("#EXTM3U\n#EXT-X-MEDIA-SEQUENCE:0\n#EXTINF:10.0,\nfile:///etc/passwd\n#EXT-X-ENDLIST\n")
    try:
        media.probe(sneaky, cfg)
        refused = False
    except Exception as e:
        refused = "playlist" in str(getattr(e, "message", e))
    ok(refused, "a playlist disguised as a video is refused before ffmpeg opens what it names")
    dash = path_in("dash.upload")
    open(dash, "w").write('<?xml version="1.0"?><MPD xmlns="urn:mpeg:dash:schema:mpd:2011" type="static" '
                          'profiles="urn:mpeg:dash:profile:isoff-live:2011"></MPD>')
    try:
        media.probe(dash, cfg)
        why = ""
    except TubeError as e:
        why = e.message
    ok("whitelist" in why, "ffmpeg refuses other formats that name outside files (DASH)")
    cache = path_in("evict-test")
    os.makedirs(cache)
    open(os.path.join(cache, "db.json"), "w").write("x" * 5000)
    for i in range(3):
        p = os.path.join(cache, f"vid{i}{youtube.CACHE_SUFFIX}")
        open(p, "w").write("y" * 5000)
        os.utime(p, (1000 + i, 1000 + i))  # vid0 played longest ago
    youtube.evict(cache, 6000, set())
    ok(sorted(os.listdir(cache)) == ["db.json", f"vid2{youtube.CACHE_SUFFIX}"],
       f"cache clean-up only deletes cached videos, oldest first: {sorted(os.listdir(cache))}")

    print("auth")
    ok(req("GET", "/api/status", auth=False)[0] == 401, "API requires sign-in")
    s, _, r = req("GET", "/", auth=False)
    ok(s == 302 and r.headers["Location"] == "/login", "page redirects to /login")
    ok(req("POST", "/api/login", {"password": "nope"}, auth=False)[0] == 401, "wrong password rejected")
    cfg["password"] = "change-me"
    ok(req("POST", "/api/login", {"password": "change-me"}, auth=False)[0] == 403, "the example password never signs in")
    cfg["password"] = "pw"
    s, _, r = req("POST", "/api/login", {"password": "pw"}, auth=False)
    cookie = r.headers["Set-Cookie"].split(";")[0]
    ok(s == 200 and "HttpOnly" in r.headers["Set-Cookie"], "login sets an HttpOnly cookie")
    ok(req("POST", "/api/knob/next", headers={"X-Requested-With": ""})[0] == 403, "POST without the header is blocked")

    def raw_request(head, body=b""):
        with socket.create_connection(("127.0.0.1", PORT), timeout=30) as c:
            c.sendall(head.encode() + b"\r\n\r\n" + body)
            return int(c.makefile("rb").readline().split()[1])

    for length, want in [("-1", 400), ("lots", 400), ("70000", 413)]:
        ok(raw_request(f"POST /api/login HTTP/1.0\r\nContent-Length: {length}", b"{}") == want,
           f"Content-Length {length} is refused before the body is read")

    print("device limit")
    login = lambda: req("POST", "/api/login", {"password": "pw"}, auth=False)
    s, _, r = login()
    second = {"Cookie": r.headers["Set-Cookie"].split(";")[0]}
    ok(s == 200 and req("GET", "/api/status", headers=second)[0] == 200, "a second device gets in")
    s, j, _ = login()
    ok(s == 409 and j["error"]["code"] == "too_many_devices", "a third is asked to wait: " + j["error"]["message"])
    ok(code("GET", "/api/status") == 200 and req("GET", "/api/status", headers=second)[0] == 200, "...and the first two carry on")
    for token in app.devices:
        if token != cookie.split("=", 1)[1]:
            app.devices[token] -= server_mod.DEVICE_IDLE_S  # the second device closed the panel a while ago
    s, _, r = login()
    third = {"Cookie": r.headers["Set-Cookie"].split(";")[0]}
    ok(s == 200, "a place frees up when a device goes quiet")
    s, _, r = req("GET", "/", headers=second)
    ok(s == 302 and r.headers["Location"] == "/login?full" and req("GET", "/api/status", headers=second)[0] == 409,
       "the returning device waits its turn")
    ok(req("POST", "/api/login", {"password": "pw"}, headers=third)[0] == 200, "signing in again doesn't take an extra place")
    app.devices.clear()
    idle = [socket.create_connection(("127.0.0.1", PORT)) for _ in range(server_mod.MAX_OPEN + 6)]
    idle[-1].settimeout(5)
    ok(idle[-1].recv(1) == b"", f"connections beyond {server_mod.MAX_OPEN} are closed")
    for c in idle:
        c.close()
    wait(lambda: server.open._value == server_mod.MAX_OPEN, "connections released", 5)
    print("panel page")
    s, body, r = req("GET", "/")
    ok(s == 200 and all(f">{tab}<".encode() in body for tab in ("Clips", "Playback", "Settings")), "page served, tabs present")
    policy = r.headers["Content-Security-Policy"]
    ok("frame-ancestors 'none'" in policy and "sha256-" in policy and r.headers["X-Content-Type-Options"] == "nosniff",
       "browser protections are on")
    for snippet, label in [(b"[hidden] { display:none !important; }", "hidden tabs really are hidden"),
                           (b"color-scheme:dark", "native dark controls"), (b"viewport-fit=cover", "phone safe areas"),
                           (b"@keyframes pulse", "the effect on screen pulses (cheap opacity animation)")]:
        ok(snippet in body, label)
    ok(b"box-shadow:inset" not in body and b"Now playing" not in body, "no costly inset shadows, no Now playing section")
    ok(req("GET", "/", headers={"If-None-Match": r.headers["ETag"]})[0] == 304, "page is cached with an ETag")
    req("PUT", "/api/effects", {"mode": "fixed", "effect_id": "none"})

    print("upload limits")
    s, j, _ = req("POST", "/api/uploads/check", {"name": "huge.mp4", "size": 50 * 1024 ** 2})
    ok(s == 413 and j["error"]["code"] == "file_too_large", "file over max rejected: " + j["error"]["message"])
    storage.roots[0].min_free = storage.roots[1].min_free = 10 ** 6 * 1024 ** 3
    s, j, _ = req("POST", "/api/uploads/check", {"name": "a.mp4", "size": 1000})
    ok(s == 507 and j["error"]["code"] == "no_space", "no space is explained: " + j["error"]["message"][:90])
    storage.roots[0].min_free = storage.roots[1].min_free = 0

    print("conversion")
    spin2 = path_in("spin2.gif")
    shutil.copy(gif, spin2)
    for f in (gif, mp4, spin2):
        ok(upload(f)[0] == 201, os.path.basename(f) + " uploaded")
    upload(junk)
    wait(lambda: len(clips()) == 4 and all(c["status"] in ("ready", "failed") for c in clips()), "conversion done")
    cs = {c["name"]: c for c in clips()}
    ok(all(cs[n]["status"] == "ready" for n in ("spin", "wide", "spin2")), "GIFs and MP4 converted")
    ok(cs["notes"]["status"] == "failed" and "isn't a video" in cs["notes"]["error"], "junk rejected: " + cs["notes"]["error"][:60])
    ok("/tmp" not in cs["notes"]["error"], "error message doesn't leak temp paths")
    ok(cs["spin"]["root"] == "USB", "new clips fill USB first")
    out = subprocess.run(["ffprobe", "-v", "error", "-print_format", "json", "-show_streams",
                          path_in("usb", "clips", store.get(cs["wide"]["id"])["file"])], capture_output=True, text=True).stdout
    streams = json.loads(out)["streams"]
    ok(len(streams) == 1 and streams[0]["codec_name"] == "h264" and (streams[0]["width"], streams[0]["height"]) == (800, 600),
       "output is 800x600 H.264, no audio")
    ok(cs["spin"]["thumb"] and req("GET", cs["spin"]["thumb"])[0] == 200, "thumbnail served")
    ok(not os.listdir(path_in("usb", "incoming")), "originals deleted after conversion")
    ok(calls("play") and all(c["selected"] for c in clips()), "the first ready clip plays; every clip starts ticked")
    ids = [c["id"] for c in clips() if c["status"] == "ready"]  # list order: spin, wide, spin2

    print("selection")
    ok(code("PATCH", "/api/clips/" + ids[1], {"selected": False}) == 200
       and not next(c for c in clips() if c["id"] == ids[1])["selected"], "untick one clip")
    ok(code("PUT", "/api/clips/selection", {"selected": False}) == 200 and not any(c["selected"] for c in clips()), "deselect all")
    ok(code("PUT", "/api/clips/selection", {"selected": True}) == 200 and all(c["selected"] for c in clips()), "select all")
    ok(code("PUT", "/api/clips/selection", {"selected": "yes"}) == 400, "bad selection value rejected")

    print("sequential playback")
    first = status()["current_id"]
    ok(first == ids[0] and calls("play")[-1][2] == 0, "plays the first clip once (loops=0)")
    order = [first] + [step_and_wait(player.fire_end) for _ in range(3)]
    ok(order == [ids[0], ids[1], ids[2], ids[0]], "clip end advances in list order and wraps")
    req("PATCH", "/api/clips/" + ids[1], {"selected": False})
    ok([step_and_wait(player.fire_end) for _ in range(2)] == [ids[2], ids[0]], "an unticked clip is skipped")
    req("PUT", "/api/clips/selection", {"selected": False})
    n = len(calls("play"))
    player.fire_end()
    wait(lambda: len(calls("play")) > n, "replay")
    ok(status()["current_id"] == ids[0] and calls("play")[-1][2] is None, "nothing ticked: the current clip loops instead of going black")
    req("PUT", "/api/clips/selection", {"selected": True})

    print("random playback")
    s, j, _ = req("PUT", "/api/playback", {"mode": "random"})
    ok(s == 200 and j["playback"] == {"mode": "random", "loops": 20, "max_seconds": 60}, "Random starts at 20 loops, 1 minute")
    ok(("loops", 20) in player.calls, "player is told to loop 20 times")
    prev, repeats = status()["current_id"], 0
    for _ in range(40):
        cur = step_and_wait(player.fire_end)
        repeats += cur == prev
        prev = cur
    ok(repeats == 0, "random never picks the same clip twice in a row (40 picks)")
    req("PATCH", "/api/clips/" + ids[1], {"selected": False})
    picks = {step_and_wait(player.fire_end) for _ in range(12)}
    ok(ids[1] not in picks and len(picks) == 2, "random only uses ticked clips")
    req("PATCH", "/api/clips/" + ids[1], {"selected": True})
    for bad in ({"max_seconds": None}, {"loops": -1}, {"mode": "shuffle"}):
        ok(code("PUT", "/api/playback", bad) == 400, f"bad playback rejected: {bad}")
    s, j, _ = req("PUT", "/api/playback", {"mode": "sequential"})
    ok((j["playback"]["loops"], j["playback"]["max_seconds"]) == (20, 60), "switching back to Sequential keeps Random's values")
    req("PUT", "/api/playback", {"mode": "random", "loops": 5, "max_seconds": 2})
    before = status()["current_id"]
    eventually(lambda: status()["current_id"] != before, "a 2 s max play time moves on by itself", 6)

    print("one + time limits")
    req("PUT", "/api/playback", {"mode": "one"})
    ok(player.loops is None, "One loops forever")
    cur = status()["current_id"]
    player.fire_end()
    time.sleep(0.4)
    ok(status()["current_id"] == cur, "One ignores end-of-clip")
    ok(step_and_wait(lambda: req("POST", "/api/playback/skip")) != cur, "Skip still moves on")
    req("PUT", "/api/playback", {"mode": "sequential", "loops": 0, "max_seconds": 1})
    cur = status()["current_id"]
    eventually(lambda: status()["current_id"] != cur, "Sequential with a 1 s limit moves on", 5)
    # Timing-sensitive: read the state directly (an HTTP round trip can take half a second on a Pi).
    req("PUT", "/api/playback", {"max_seconds": 2})
    cur = store.state()["current_id"]
    wait(lambda: store.state()["current_id"] != cur, "2 s limit", 6)
    cur = store.state()["current_id"]
    time.sleep(1.0)
    player.fire_start()  # the picture came up late (static + loading): the 2 s count from now
    t_start = time.monotonic()
    time.sleep(1.4)      # past the original deadline, before the new one
    still = store.state()["current_id"] == cur
    ok(still and time.monotonic() - t_start < 2.0, "the time limit counts from when the picture appears")
    wait(lambda: store.state()["current_id"] != cur, "limit after video-start", 6)
    req("PUT", "/api/playback", {"loops": 0, "max_seconds": None})
    cur = status()["current_id"]
    time.sleep(1.5)
    ok(status()["current_id"] == cur, "no limit: stays until the clip ends")

    print("hardware knob")
    # (time the step happened, direction[, time it was read]); a click is a burst ending after 80 ms of stillness.
    for votes, steps, want, label in [
        (1, [(0.000, 1), (0.002, 1), (0.004, -1), (0.060, 1), (0.130, 1), (0.300, 1), (0.301, 1), (0.600, -1), (0.601, 1)],
         [1, 1, -1], "a bouncy click counts once"),
        (1, [(5.000, 1, 5.000), (5.008, 1, 5.200), (5.012, 1, 5.210), (7.000, 1, 7.000), (7.009, 1, 7.300)],
         [1, 1], "a slow channel change between reads doesn't split a click (event timestamps decide)"),
        (2, [(10.000, 1), (10.008, 1), (10.012, 1), (12.000, 1), (12.020, -1), (12.025, -1), (14.000, -1), (14.006, -1)],
         [1, -1, -1], "geared knob: 2 steps must agree, so a stray step when reversing is outvoted"),
    ]:
        got, now = [], [0.0]
        kcfg = {"knob": {"device": None, "invert": False, "events_per_notch": votes, "debounce_ms": 80}}
        knob = Knob(kcfg, got.append, clock=lambda: now[0])
        for happened, value, *read_at in steps:
            now[0] = read_at[0] if read_at else happened
            knob._handle(value, happened if read_at else None)
        ok(got == want, f"{label}: {got}")
    kcfg["knob"].update(invert=True, events_per_notch=1)
    knob._handle(1, 100.0)
    ok(got[-1:] == [-1], "invert reverses the direction")

    print("effects + knob")
    j = effects_state()
    cat, dial = j["catalog"], j["knob_effects"]
    ok(len(cat) == 53 and cat[0]["id"] == "none" and all(c["group"] for c in cat), "53 effects in groups, None first")
    shaders = os.path.join(os.path.dirname(fx.__file__), "..", "render", "shaders")
    ok(all(os.path.exists(os.path.join(shaders, c["id"] + ".frag")) for c in cat), "every effect has a renderer shader")
    ok(len(dial) == 13 and dial[:2] == ["none", "crt"] and not {"rotate180", "kaleidoscope", "psychedelic"} & set(dial),
       "13 knob positions, None and Curved CRT first")
    ok(sorted(c["knob"] for c in cat if c["knob"]) == list(range(1, 14)) and any(c["cost"] == "heavy" for c in cat),
       "knob positions numbered 1-13; heavy effects flagged")
    for bad in ({"mode": "sideways"}, {"mode": "none"}, {"effect_id": "blur"}, {"off": ["nope"]}, {"off": "bw"},
                {"randomizer": {"duration": {"mode": "range", "min": 9, "max": 2}}}):
        ok(code("PUT", "/api/effects", bad) == 400, f"bad effects setting rejected: {bad}")
    ok(effects_state()["off"] == [] and code("PUT", "/api/effects", {"off": ["sepia", "bw"]}) == 200
       and effects_state()["off"] == ["bw", "sepia"], "effects can be unticked (kept in list order)")
    req("PUT", "/api/effects", {"off": []})
    ok(code("PUT", "/api/effects", {"mode": "sequential"}) == 200, "Sequential effect mode accepted")
    for effect in ("bw", "none"):
        req("PUT", "/api/effects", {"mode": "fixed", "effect_id": effect})
        eventually(lambda: player.effect == effect, f"{effect} applied")
    req("POST", "/api/knob/next")
    s = effects_state()
    ok(s["mode"] == "fixed" and s["effect_id"] == dial[1] and s["knob_pos"] == 1, "knob next shows the next position: " + s["effect_id"])
    eventually(lambda: player.effect == dial[1], "the knob's effect is on screen")
    req("POST", "/api/knob/prev")
    req("POST", "/api/knob/prev")
    ok(effects_state()["effect_id"] == dial[12], "the knob wraps from position 1 to 13")
    for _ in range(13):
        req("POST", "/api/knob/next")
    ok(effects_state()["effect_id"] == dial[12], "13 clicks go once around the dial")
    req("PUT", "/api/effects", {"mode": "random"})
    req("POST", "/api/knob/next")
    s = effects_state()
    ok(s["mode"] == "fixed" and s["effect_id"] == dial[0], "the knob in Random mode switches to One at the knob position")
    req("PUT", "/api/effects", {"mode": "fixed", "effect_id": dial[5]})
    req("POST", "/api/knob/next")
    ok(effects_state()["effect_id"] == dial[6], "picking an effect in the panel moves the knob there")
    custom = ["vhs", "none", "thermal"]
    ok(code("PUT", "/api/settings", {"changes": {"knob.effects": custom}}) == 200 and effects_state()["knob_effects"] == custom,
       "the knob's positions are a setting")
    numbered = sorted((c for c in effects_state()["catalog"] if c["knob"]), key=lambda c: c["knob"])
    ok([c["id"] for c in numbered] == custom, "...and the panel numbers them")
    req("PUT", "/api/effects", {"mode": "fixed", "effect_id": "none"})
    req("POST", "/api/knob/next")
    req("POST", "/api/knob/next")
    ok(effects_state()["effect_id"] == "vhs", "the knob steps through the new positions and wraps")
    for bad in ([], ["vhs"], ["vhs", "nope"], ["vhs", "vhs"]):
        ok(code("PUT", "/api/settings", {"changes": {"knob.effects": bad}}) == 400, f"bad knob positions rejected: {bad}")
    req("DELETE", "/api/settings/knob.effects")
    ok(effects_state()["knob_effects"] == dial, "reset brings back the default positions")
    n = len(calls("effect"))
    req("PUT", "/api/effects", {"mode": "random", "randomizer": {"duration": {"mode": "fixed", "fixed": 1}}})
    time.sleep(4.5)
    ok(len(calls("effect", n)) >= 2, f"the randomizer rolls effects over time ({len(calls('effect', n))} changes)")
    req("PUT", "/api/effects", {"mode": "fixed", "effect_id": "none", "randomizer": {"duration": {"mode": "range", "min": 2, "max": 20}}})

    print("effect engine")
    applied = []
    eng = engine(lambda e: (time.sleep(0.4), applied.append(e)))
    eng.start()
    eng.update({"mode": "fixed", "effect_id": "bw"})
    time.sleep(0.15)
    eng.update({"effect_id": "sepia"})
    eventually(lambda: applied and applied[-1] == "sepia", "a change made mid-switch is not lost", 5)
    eng.stop()

    spans = []
    eng = engine(lambda e: (spans.append([time.monotonic()]), time.sleep(0.5), spans[-1].append(time.monotonic())))
    eng.start()
    eng.update({"mode": "random", "randomizer": {"duration": {"mode": "fixed", "fixed": 1}}})
    wait(lambda: len(spans) >= 4 and len(spans[3]) == 2, "four random switches", 15)
    eng.stop()
    gaps = [spans[i + 1][0] - spans[i][1] for i in range(1, 3)]  # spans[0] is the start-up roll
    ok(all(g >= 0.9 for g in gaps), f"random dwell is timed from when the screen switched (gaps {[round(g, 2) for g in gaps]} s)")

    seen = []
    eng = engine(seen.append)
    eng.update({"mode": "fixed", "effect_id": "sepia"})
    eng.update({"mode": "sequential", "randomizer": {"duration": {"mode": "fixed", "fixed": 1}}})
    eng.start()
    wait(lambda: len(seen) >= 3, "three sequential switches", 8)
    eng.stop()
    i = fx.IDS.index("sepia")
    ok(seen[:3] == [fx.IDS[(i + k) % len(fx.IDS)] for k in (1, 2, 3)], f"Sequential steps through effects after the chosen one: {seen[:3]}")

    ticked = ["bw", "sepia", "vhs"]
    off = [i for i in fx.IDS if i not in ticked]
    for mode in ("random", "sequential"):
        seen = []
        eng = engine(seen.append)
        eng.update({"off": off, "mode": mode, "effect_id": "sepia", "randomizer": {"duration": {"mode": "fixed", "fixed": 1}}})
        eng.start()
        wait(lambda: len(seen) >= 3, f"three {mode} switches", 8)
        eng.stop()
        ok(set(seen[:3]) <= set(ticked), f"{mode} only uses ticked effects: {seen[:3]}")
    order = [i for i in fx.IDS if i in ticked]
    k = order.index("sepia")
    ok(seen[:3] == [order[(k + j) % 3] for j in (1, 2, 3)], f"...and Sequential keeps list order among them: {seen[:3]}")
    seen = []
    eng = engine(seen.append)
    eng.update({"off": list(fx.IDS), "mode": "random"})
    eng.start()
    wait(lambda: seen, "nothing ticked", 5)
    eng.stop()
    ok(seen[0] == "none", "with nothing ticked, Random shows None")

    tries = []

    def flaky(effect):
        tries.append(effect)
        if len(tries) < 3:
            raise PlayerError("player: property unavailable")

    eng = engine(flaky)
    eng.retry_after = 0.2
    eng.update({"mode": "fixed", "effect_id": "bw"})
    eng.start()
    eventually(lambda: len(tries) >= 3 and eng.settings()["apply_error"] is None,
               "a hard failure is retried after a pause, then the warning clears", 5)
    eng.stop()
    idle = []
    eng = engine(idle.append, playing=False)
    eng.start()
    time.sleep(0.3)
    eng.stop()
    ok(all(e == "none" for e in idle), "no effects are rolled while nothing is playing")

    print("background work + renderer link")
    lp = lowprio(["echo", "hi"])
    ok((os.path.basename(lp[0]) == "nice" and lp[1:3] == ["-n", "19"]) or not shutil.which("nice"), "background work runs at the lowest priority")
    ok(lowprio(["definitely-not-installed-xyz"]) == ["definitely-not-installed-xyz"], "missing programs still report 'not installed'")
    props = {"version": "tube-render 9.9", "path": "/x.mp4", "estimated-vf-fps": 30.0, "frame-drop-count": 0, "width": 800, "height": 600}
    renderer_calls = []

    def fake_renderer(path, answers):
        srv = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        srv.bind(path)
        srv.listen(5)

        def serve(c):
            buf = b""
            while d := c.recv(65536):
                buf += d
                while b"\n" in buf and answers:
                    line, buf = buf.split(b"\n", 1)
                    m = json.loads(line)
                    cmd = m["command"]
                    if cmd[0] == "get_property":
                        reply = {"error": "success" if cmd[1] in props else "property unavailable", "data": props.get(cmd[1])}
                    else:
                        renderer_calls.append(cmd)
                        reply = {"error": "success", "data": None}
                    c.sendall(json.dumps({"request_id": m["request_id"], **reply}).encode() + b"\n")

        def accept():
            while True:
                threading.Thread(target=serve, args=(srv.accept()[0],), daemon=True).start()

        threading.Thread(target=accept, daemon=True).start()

    live_sock, mute_sock = path_in("fake-render.sock"), path_in("mute-render.sock")
    fake_renderer(live_sock, True)
    fake_renderer(mute_sock, False)
    t0 = time.time()
    try:
        ipc_command(mute_sock, ["get_property", "x"], 0.4)
        timed_out = False
    except PlayerTimeout:
        timed_out = True
    ok(timed_out and time.time() - t0 < 2, "an unresponsive renderer gives a clear timeout")
    lines = []
    diag_cfg = {"player": {"socket": live_sock}, "data_dir": path_in("data")}
    rc = diagnose.run(diag_cfg, out=lines.append, settle=0.02, force=True)
    text = "\n".join(lines)
    ok(rc == 0 and all(i in text for i in fx.IDS) and "tube-render 9.9" in text, "diagnose lists every effect against a (fake) renderer")
    ok(len([c for c in renderer_calls if c[:2] == ["set_property", "effect"]]) >= len(fx.IDS), "...switching to each one")
    ok(diagnose.run(diag_cfg, out=lambda *_: None, settle=0.01) in (0, 2), "diagnose is safe to run without --force")

    print("sleep / wake")
    req("PUT", "/api/playback", {"mode": "random", "loops": 3, "max_seconds": 30})
    req("PUT", "/api/effects", {"mode": "sequential", "randomizer": {"duration": {"mode": "fixed", "fixed": 7}}})
    ok(Store(store.path).state()["effect"]["mode"] == "sequential", "Sequential effects survive a restart")
    req("POST", "/api/power", {"state": "sleep"})
    ok(status()["asleep"] and ("power", False) in player.calls[-3:], "sleep switches the screen's signal off")
    req("PUT", "/api/effects", {"mode": "fixed", "effect_id": "bw"})
    before = effects_state()["knob_pos"]
    n = len(player.calls)
    t_wake = time.time()
    req("POST", "/api/knob/next")
    time.sleep(0.3)
    s = effects_state()
    ok(not status()["asleep"] and s["knob_pos"] == before, "a knob turn wakes without changing the effect")
    pb = req("GET", "/api/playback")[1]["playback"]
    ok(pb == {"mode": "sequential", "loops": 0, "max_seconds": None}, f"switching on resets clips to Sequential with no limits: {pb}")
    d = s["randomizer"]["duration"]
    ok(s["mode"] == "random" and (d["mode"], d["min"], d["max"]) == ("range", 2, 20), "...and effects to Random every 2-20 s")
    ok(s["effect_id"] == "bw", "...keeping the chosen effect and knob position")
    ok(("power", True) in player.calls[n:], "waking switches the signal back on")
    wait(lambda: player.file is not None, "playback resumes on wake")
    ok(time.time() - t_wake >= cfg["screen"]["wake_delay_s"] - 0.1, "the picture waits for the screen to find the signal")
    ok(not calls("channel", n), "no static for the first clip after waking")
    wake_cfg = {"on_wake.clip_mode": "random", "on_wake.effect_mode": "fixed", "on_wake.effect_min_s": 5, "on_wake.effect_max_s": 9}
    ok(code("PUT", "/api/settings", {"changes": wake_cfg}) == 200, "what switching on resets to is a setting")
    req("POST", "/api/power", {"state": "sleep"})
    req("POST", "/api/power", {"state": "wake"})
    s, pb = effects_state(), req("GET", "/api/playback")[1]["playback"]
    ok(pb == {"mode": "random", "loops": 0, "max_seconds": 60}, f"...clips (Random gets a 60 s limit when none is set): {pb}")
    d = s["randomizer"]["duration"]
    ok(s["mode"] == "fixed" and (d["min"], d["max"]) == (5, 9), "...and effects")
    req("PUT", "/api/settings", {"changes": {"on_wake.reset": False}})
    req("PUT", "/api/playback", {"mode": "one"})
    req("POST", "/api/power", {"state": "sleep"})
    req("POST", "/api/power", {"state": "wake"})
    ok(req("GET", "/api/playback")[1]["playback"]["mode"] == "one", "with the reset off, switching on keeps the modes")
    for key in [*wake_cfg, "on_wake.reset"]:
        req("DELETE", "/api/settings/" + key)
    req("PUT", "/api/playback", {"mode": "sequential", "loops": 0, "max_seconds": None})

    print("old-TV touches")
    n = len(player.calls)
    req("POST", "/api/knob/next")
    s = effects_state()
    name = fx.NAMES[s["knob_effects"][s["knob_pos"]]]
    ok(("channel", 0, name) in player.calls[n:], f"a knob turn shows the effect's name ({name}), no static")
    n = len(player.calls)
    req("PUT", "/api/effects", {"mode": "random"})
    time.sleep(0.5)
    ok(not calls("channel", n), "other effect changes show no name and no static")
    n = len(player.calls)
    req("POST", "/api/playback/skip")
    wait(lambda: calls("play", n), "skip plays the next clip")
    kinds = [c[0] for c in player.calls[n:]]
    ok("channel" in kinds and kinds.index("channel") < kinds.index("play")
       and calls("channel", n)[0][1] == cfg["screen"]["static_ms"], "static between clips, sent before the clip")
    n = len(player.calls)
    ok(code("POST", "/api/screen/preview", {"zoom": 0.9, "corner": 0.1}) == 200, "fit preview accepted")
    fit = calls("fit", n)[-1][1]
    ok(fit["zoom"] == 0.9 and fit["stretch"] == 1.0 and cfg["screen"]["zoom"] == 1.0, "preview keeps the saved values it doesn't change, and saves nothing")
    ok(code("POST", "/api/screen/preview", {"zoom": "big"}) == 400, "bad preview rejected")
    n = len(player.calls)
    ok(code("PUT", "/api/settings", {"changes": {"screen.corner": 0.08}}) == 200
       and any(c[1]["corner"] == 0.08 for c in calls("screen", n)), "a saved fit setting goes to the screen at once")
    ok(code("PUT", "/api/settings", {"changes": {"screen.zoom": 5}}) == 400, "out-of-range fit rejected")
    req("DELETE", "/api/settings/screen.corner")
    for when, want in [(datetime(2026, 11, 26, 20, 5), "8:05 PM"), (datetime(2026, 11, 27, 0, 0), "12:00 AM"),
                       (datetime(2026, 11, 27, 12, 30), "12:30 PM"), (datetime(1970, 1, 1, 0, 5), None)]:
        ok(controller.clock_tick(when) == want, f"VCR clock at {when:%H:%M} {when.year}: {want}")
    ok(("clock", "8:05 PM", 10) in player.calls, "the clock shows for 10 s")
    cfg["screen"].update(clock_24h=True, clock_secs=4)
    ok(controller.clock_tick(datetime(2026, 11, 26, 20, 5)) == "20:05" and ("clock", "20:05", 4) in player.calls,
       "24-hour clock, shown for a set time")
    cfg["screen"].update(clock_24h=False, clock_secs=10, clock=False)
    ok(controller.clock_tick(datetime(2026, 11, 26, 20, 10)) is None, "no clock when it's switched off")
    cfg["screen"]["clock"] = True

    print("youtube")
    ok(code("POST", "/api/clips/youtube", {"url": "https://example.com/watch?v=x"}) == 400, "non-YouTube URL rejected")
    s, j, _ = req("POST", "/api/clips/youtube", {"url": "https://www.youtube.com/watch?v=BAD"})
    ok(s == 502 and "unavailable" in j["error"]["message"], "yt-dlp failure surfaced: " + j["error"]["message"][:60])
    ok(code("POST", "/api/clips/youtube", {"url": "https://youtu.be/abcdefghijk"}) == 201, "YouTube clip added")
    yt = next(c for c in clips() if c["type"] == "youtube")
    ok(yt["name"] == "Fake Video" and yt["available"] and yt["selected"], "shows as a ticked clip with the video's title")
    ok(code("POST", "/api/clips/youtube", {"url": "https://youtu.be/abcdefghijk"}) == 409, "duplicate rejected")
    req("POST", "/api/clips/" + yt["id"] + "/play")
    wait(lambda: player.file and "abcdefghijk" in player.file, "YouTube clip cached then played")
    ok(player.file.startswith(path_in("usb", "cache")), "the cache lives on the first available drive")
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
    cfg["transcode"]["video_args"] = ["-c:v", "libx264", "-preset", "veryslow", "-crf", "18"]
    cfg["max_upload_gb"] = 1
    before = len(clips())
    for i in range(3):
        shutil.copy(big, path_in(f"long{i}.mp4"))
        ok(upload(path_in(f"long{i}.mp4"))[0] == 201, f"long{i} queued")
    wait(lambda: any(c["status"] == "processing" for c in clips()), "one clip converting")
    states = sorted(c["status"] for c in clips() if c["name"].startswith("long"))
    ok(states == ["processing", "queued", "queued"], f"only one conversion runs at a time: {states}")
    eventually(lambda: any((c.get("progress") or {}).get("copy") is False for c in clips()),
               "the panel is told a 720p clip is being converted, not copied")
    ok(all((c.get("progress") or {}).get("copy") is None for c in clips() if c["status"] == "queued"), "waiting clips aren't labelled yet")
    waiting = next(c for c in clips() if c["status"] == "queued")
    ok(code("DELETE", "/api/clips/" + waiting["id"]) == 200 and all(c["id"] != waiting["id"] for c in clips()), "cancel a waiting clip")
    ok(req("DELETE", "/api/jobs")[1]["canceled"] >= 1, "cancel all")
    wait(lambda: len(clips()) == before, "running and waiting clips removed")
    ok(not os.listdir(path_in("usb", "incoming")) and not [f for f in os.listdir(path_in("usb", "clips")) if f.endswith(".part")],
       "no leftovers in incoming, no partial output")

    print("delete")
    cur = status()["current_id"]
    ok(code("DELETE", "/api/clips/" + cur) == 200, "delete the current clip")
    time.sleep(0.4)
    nxt = status()["current_id"]
    ok(nxt and nxt != cur, "playback moves to another clip")
    ok(code("DELETE", "/api/clips/" + cur) == 404, "deleting twice is a clean 404")
    req("PUT", "/api/clips/order", {"ids": list(reversed([c["id"] for c in clips()]))})
    ok(code("PATCH", "/api/clips/" + nxt, {"name": "Renamed"}) == 200 and any(c["name"] == "Renamed" for c in clips()), "reorder + rename")

    print("storage + recovery")
    rep = req("GET", "/api/storage")[1]
    ok(rep["roots"][0]["name"] == "USB" and rep["roots"][0]["available"], "storage report")
    s2 = Storage({"storage": [{"name": "USB", "path": path_in("nousb"), "mount_point": "/definitely/not/mounted"},
                              {"name": "SD", "path": path_in("sd2"), "min_free_gb": 0}]})
    ok(s2.reserve(1000, 0).root.name == "SD", "an unmounted USB drive is skipped for SD")
    store.add({"id": "dead000000", "name": "x", "type": "file", "status": "processing", "root": "USB", "file": "x.mp4"})
    open(path_in("usb", "incoming", "stale.upload"), "w").write("x")
    library.recover()
    ok(store.get("dead000000")["status"] == "failed" and not os.listdir(path_in("usb", "incoming")),
       "interrupted conversions are recovered after a power cut")
    store.delete("dead000000")

    print("settings")
    s, j, _ = req("GET", "/api/settings")
    by = {x["key"]: x for x in j["settings"]}
    ok(s == 200 and 35 <= len(by) <= 50, f"{len(by)} meaningful settings listed")
    hidden = ("display.off_command", "transcode.video_args", "bind", "player.type", "thumbnail.width")
    ok(not set(hidden) & set(by), "command-running and not-worth-changing settings aren't shown")
    ok({"max_upload_gb", "cache.max_gb", "knob.invert", "transcode.fit"} <= set(by), "the useful ones are")
    ok(code("PUT", "/api/settings", {"changes": {"display.off_command": "rm -rf /"}}) == 403, "a locked setting can't be changed from the panel")
    changes = {"max_upload_gb": 12, "knob.invert": True, "transcode.fit": "fit"}
    s, j, _ = req("PUT", "/api/settings", {"changes": changes})
    ok(s == 200 and all(config.get_path(cfg, k) == v for k, v in changes.items()), "changes apply live")
    ok(json.load(open(cfg["_overrides_path"])) == changes, "...are saved to settings.json")
    ok(json.load(open(cfg_path))["max_upload_gb"] == 0.01, "...and the config file is never rewritten")
    by = {x["key"]: x for x in j["settings"]}
    ok(by["max_upload_gb"]["overridden"] and by["max_upload_gb"]["file_value"] == 0.01, "overridden values show the file value")
    ok(config.load(cfg_path)["max_upload_gb"] == 12, "changes survive a restart")
    for bad, why in [({"port": 0}, "out of range"), ({"transcode.fit": "zoom"}, "bad choice"), ({"nope": 1}, "unknown"),
                     ({"max_upload_gb": "lots"}, "wrong type"),
                     ({"storage": [{"name": "USB", "path": "relative", "min_free_gb": 0}]}, "relative drive folder")]:
        ok(code("PUT", "/api/settings", {"changes": bad}) == 400, f"rejected: {why}")
    s, j, _ = req("PUT", "/api/settings", {"changes": {"storage": [{"name": "SD", "path": path_in("sd"), "min_free_gb": 2}]}})
    ok(s == 400 and "USB" in j["error"]["message"], "can't drop a drive that holds clips: " + j["error"]["message"][:70])
    ok(req("PUT", "/api/settings", {"changes": {"port": 8081}})[1]["restart_pending"] == ["port"], "restart-only settings are flagged")
    req("DELETE", "/api/settings/port")
    ok(cfg["port"] == PORT and "port" not in cfg["_overrides"], "reset restores the config file's value")
    cfg["allow_advanced_settings"] = True
    marker = path_in("display-off.marker")
    ok(code("PUT", "/api/settings", {"changes": {"display.off_command": "touch " + marker,
                                                 "transcode.video_args": ["-c:v", " ", "libx264"]}}) == 200,
       "advanced settings are editable once the config file allows it")
    ok("display.off_command" in {x["key"] for x in req("GET", "/api/settings")[1]["settings"]}, "...and shown")
    ok(cfg["transcode"]["video_args"] == ["-c:v", "libx264"], "line lists are trimmed")
    req("POST", "/api/power", {"state": "sleep"})
    ok(os.path.exists(marker), "the edited display command runs on sleep")
    req("POST", "/api/power", {"state": "wake"})
    cfg["allow_advanced_settings"] = False

    print("password")
    ok(code("POST", "/api/password", {"current": "wrong", "new": "newsecret-1"}) == 401, "wrong current password refused")
    ok(code("POST", "/api/password", {"current": "pw", "new": "ninechars"}) == 400, "short password refused")
    old_cookie = cookie
    s, _, r = req("POST", "/api/password", {"current": "pw", "new": "newsecret-1"})
    cookie = r.headers["Set-Cookie"].split(";")[0]
    ok(s == 200 and code("GET", "/api/status") == 200, "this device stays signed in")
    cookie, new_cookie = old_cookie, cookie
    ok(code("GET", "/api/status") == 401, "other devices are signed out")
    cookie = new_cookie
    ok(req("POST", "/api/login", {"password": "newsecret-1"}, auth=False)[0] == 200, "the new password works")
    ok(json.load(open(cfg["_overrides_path"]))["password"] == "newsecret-1" and (os.stat(cfg["_overrides_path"]).st_mode & 0o077) == 0,
       "it's stored privately in settings.json")
    killed = []
    real_kill = server_mod.os.kill
    server_mod.os.kill = lambda pid, sig: killed.append(sig)
    ok(code("POST", "/api/restart") == 200, "the restart endpoint answers")
    time.sleep(0.8)
    server_mod.os.kill = real_kill
    ok(len(killed) == 1, "...and asks the service to exit, so systemd restarts it")

    print("schedule")
    s, j, _ = req("GET", "/api/schedule")
    ok(all(v["wake"] == "20:00" for v in j["schedule"].values())
       and [j["schedule"][d]["sleep"] for d in ("mon", "thu", "fri", "sun")] == ["21:00", "21:00", "00:00", "00:00"]
       and "timezone" in j["clock"], "default: on at 20:00 daily, off at 21:00 Mon-Thu and midnight Fri-Sun; clock info shown")
    ok(code("PUT", "/api/schedule", {"days": {"mon": {"wake": "07:30", "sleep": "23:00"}}}) == 200, "set one day")
    for bad, why in [({"mon": {"wake": "25:00"}}, "bad time"), ({"mon": {"wake": "23:00"}}, "wake and sleep can't match"),
                     ({"funday": {"wake": "07:30"}}, "unknown day")]:
        ok(code("PUT", "/api/schedule", {"days": bad}) == 400, f"rejected: {why}")
    s, j, _ = req("PUT", "/api/schedule", {"all": {"wake": "08:00", "sleep": "22:00"}})
    ok(all(v == {"wake": "08:00", "sleep": "22:00"} for v in j["schedule"].values()), "all days at once")
    s, j, _ = req("PUT", "/api/schedule", {"days": {"wed": {"wake": None}, "sun": {"wake": None, "sleep": None}}})
    ok(j["schedule"]["wed"] == {"wake": None, "sleep": "22:00"} and j["schedule"]["sun"] == {"wake": None, "sleep": None},
       "None for a single day or a single time")

    class Log(list):
        def sleep(self):
            self.append("sleep")

        def wake(self):
            self.append("wake")

    def scheduler_at(when, synced=True):
        """A scheduler on the test store with its own clock (moved via clock[0]) and a logging controller."""
        log, clock = Log(), [when]
        return Scheduler(store, log, now=lambda: clock[0], synced=lambda: synced), log, clock

    def ticks(sc, clock, *times):
        for when in times:
            clock[0] = when
            sc.tick()

    sc, log, clock = scheduler_at(datetime(2026, 11, 24, 12, 0))  # Tuesday noon
    sc.tick()
    ok(log == ["wake"], "booting mid-day applies the latest event (wake at 08:00)")
    ticks(sc, clock, datetime(2026, 11, 24, 21, 59))
    ok(log == ["wake"], "nothing happens before the sleep time")
    ticks(sc, clock, datetime(2026, 11, 24, 22, 0, 20))
    ok(log == ["wake", "sleep"], "sleeps at 22:00")
    for when, want, label in [(datetime(2026, 11, 25, 3, 0), ["sleep"], "booting at 03:00 comes up asleep (last night's sleep)"),
                              (datetime(2026, 11, 29, 12, 0), ["sleep"], "a day with None/None carries the previous night's state")]:
        sc, log, _ = scheduler_at(when)
        sc.tick()
        ok(log == want, label)
    sc, log, clock = scheduler_at(datetime(2026, 11, 25, 7, 59))  # Wednesday: no wake time
    sc.tick()
    ticks(sc, clock, datetime(2026, 11, 25, 8, 1))
    ok(log == ["sleep"], "Wednesday has no wake time, so 08:00 does nothing")
    ticks(sc, clock, datetime(2026, 11, 25, 22, 1))
    ok(log == ["sleep", "sleep"], "Wednesday still sleeps at 22:00")
    sc, log, _ = scheduler_at(datetime(2026, 11, 24, 12, 0), synced=False)
    sc.tick()
    ok(log == [], "the schedule waits until the clock is synced")
    # Overnight: a sleep time earlier than the wake time is the next morning.
    req("PUT", "/api/schedule", {"days": {"fri": {"wake": "20:00", "sleep": "00:00"}, "sat": {"wake": None, "sleep": None}}})
    sc, log, clock = scheduler_at(datetime(2026, 11, 27, 19, 0))  # Friday 19:00; Thursday slept at 22:00
    sc.tick()
    ticks(sc, clock, datetime(2026, 11, 27, 20, 0, 5), datetime(2026, 11, 27, 23, 59))
    ok(log == ["sleep", "wake"], "Friday wakes at 20:00 and is still awake at 23:59")
    ticks(sc, clock, datetime(2026, 11, 28, 0, 0, 10))
    ok(log == ["sleep", "wake", "sleep"], "Friday's 00:00 sleep happens at midnight that night")
    sc, log, _ = scheduler_at(datetime(2026, 11, 28, 0, 30))
    sc.tick()
    ok(log == ["sleep"], "booting at 00:30 on Saturday comes up asleep (Friday's overnight sleep)")
    req("PUT", "/api/schedule", {"all": {"wake": None, "sleep": None}})
    sc, log, _ = scheduler_at(datetime(2026, 11, 24, 12, 0))
    sc.tick()
    ok(log == [], "None every day: the schedule never fires")

    print(f"\nALL {passed} CHECKS PASSED")
finally:
    server.shutdown()
    shutil.rmtree(tmp, ignore_errors=True)
