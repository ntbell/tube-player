from __future__ import annotations

import base64
import hashlib
import hmac
import http.cookies
import ipaddress
import json
import logging
import os
import re
import signal
import socket
import threading
import time
import urllib.parse
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

from . import effects
from .player import FIT_KEYS
from .util import TubeError, after

log = logging.getLogger("tube.server")
WEB_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), "web")
COOKIE = "tube_session"
DEFAULT_PASSWORDS = {"", "change-me"}  # the example config's: never accepted for sign-in
MAX_OPEN = 24  # open connections (each browser opens several)
DEVICE_IDLE_S = 30  # a device that hasn't asked for anything this long gives up its place (the panel polls)

ROUTES = [
    ("GET", r"^/api/state$", "state"),
    ("GET", r"^/api/status$", "status"),
    ("GET", r"^/api/clips$", "clips"),
    ("GET", r"^/api/storage$", "storage"),
    ("GET", r"^/api/jobs$", "jobs"),
    ("GET", r"^/api/effects$", "effects_get"),
    ("PUT", r"^/api/effects$", "effects_put"),
    ("POST", r"^/api/uploads/check$", "upload_check"),
    ("PUT", r"^/api/uploads/([0-9a-f]+)$", "upload_put"),
    ("DELETE", r"^/api/uploads/([0-9a-f]+)$", "upload_delete"),
    ("POST", r"^/api/clips/youtube$", "youtube_add"),
    ("PUT", r"^/api/clips/order$", "clips_order"),
    ("PATCH", r"^/api/clips/([0-9a-f]+)$", "clip_patch"),
    ("DELETE", r"^/api/clips/([0-9a-f]+)$", "clip_delete"),
    ("POST", r"^/api/clips/([0-9a-f]+)/play$", "clip_play"),
    ("GET", r"^/api/clips/([0-9a-f]+)/thumb$", "clip_thumb"),
    ("PUT", r"^/api/clips/selection$", "clips_selection"),
    ("GET", r"^/api/playback$", "playback_get"),
    ("PUT", r"^/api/playback$", "playback_put"),
    ("POST", r"^/api/playback/skip$", "playback_skip"),
    ("GET", r"^/api/schedule$", "schedule_get"),
    ("PUT", r"^/api/schedule$", "schedule_put"),
    ("GET", r"^/api/settings$", "settings_get"),
    ("PUT", r"^/api/settings$", "settings_put"),
    ("DELETE", r"^/api/settings/([A-Za-z0-9_.]+)$", "settings_reset"),
    ("POST", r"^/api/password$", "password"),
    ("POST", r"^/api/restart$", "restart"),
    ("POST", r"^/api/knob/(next|prev)$", "knob"),
    ("POST", r"^/api/power$", "power"),
    ("POST", r"^/api/screen/preview$", "screen_preview"),
    ("DELETE", r"^/api/jobs$", "jobs_cancel_all"),
]


def _page_policy(page: bytes) -> str:
    """Content-Security-Policy: only the page's own script runs, and no other site can embed it."""
    scripts = re.findall(rb"<script>(.*?)</script>", page.replace(b"\r\n", b"\n"), re.S)
    hashes = " ".join("'sha256-" + base64.b64encode(hashlib.sha256(s).digest()).decode() + "'" for s in scripts)
    return (f"default-src 'self'; script-src {hashes}; style-src 'self' 'unsafe-inline'; img-src 'self' data:; "
            "frame-ancestors 'none'; base-uri 'none'; form-action 'self'")


class App:
    def __init__(self, cfg, store, storage, library, controller, settings, scheduler):
        self.cfg, self.store, self.storage = cfg, store, storage
        self.library, self.controller = library, controller
        self.settings, self.scheduler = settings, scheduler
        self.key_path = os.path.join(cfg["data_dir"], "secret.key")
        if not os.path.exists(self.key_path):
            with open(self.key_path, "wb") as f:
                f.write(os.urandom(32))
            os.chmod(self.key_path, 0o600)
        self.refresh_key()
        self.failures: dict = {}
        self.shutdown = None  # set by make_server
        self.devices: dict = {}  # sign-in token -> when it was last heard from
        self.devices_lock = threading.Lock()
        self.static: dict = {}
        for name in ("index.html", "login.html"):
            with open(os.path.join(WEB_DIR, name), "rb") as f:
                body = f.read()
            self.static[name] = (body, '"' + hashlib.md5(body).hexdigest() + '"', _page_policy(body))

    def refresh_key(self):
        with open(self.key_path, "rb") as f:
            # Changing the password also invalidates every remembered device.
            self.key = hashlib.sha256(f.read() + self.cfg["password"].encode()).digest()
        self.devices = {}

    def _sign(self, text: str) -> str:
        return hmac.new(self.key, text.encode(), hashlib.sha256).hexdigest()

    def sign_in(self, old: str = "") -> str:
        """Gives a device a place and a signed, expiring cookie (returns the Set-Cookie value)."""
        age = self.cfg["session_days"] * 86400
        body = f"{int(time.time() + age)}-{os.urandom(8).hex()}"  # the random part tells devices apart
        tok = body + "." + self._sign(body)
        self.admit(tok, old)
        return f"{COOKIE}={tok}; Max-Age={age}; Path=/; HttpOnly; SameSite=Strict"

    def token_ok(self, tok: str) -> bool:
        body, _, sig = (tok or "").partition(".")
        exp = body.partition("-")[0]
        return hmac.compare_digest(sig.encode(), self._sign(body).encode()) and int(exp) > time.time()

    def admit(self, tok: str, old: str = ""):
        """Keeps or takes a place on the panel; refuses a device beyond max_devices. old: the token it replaces."""
        with self.devices_lock:
            now = time.monotonic()
            self.devices = {t: seen for t, seen in self.devices.items() if now - seen < DEVICE_IDLE_S and t != old}
            limit = self.cfg["max_devices"]
            if tok not in self.devices and len(self.devices) >= limit:
                raise TubeError("too_many_devices", f"{limit} device{'s are' if limit > 1 else ' is'} already using the "
                                "panel. Close it on one of them and wait half a minute.", 409)
            self.devices[tok] = max(now, self.devices.get(tok, now))

    def heard_from(self, tok: str, when: float):
        with self.devices_lock:
            self.devices[tok] = when


class Handler(BaseHTTPRequestHandler):
    server_version = "tube"
    timeout = 20  # per read or write; uploads get longer. HTTP/1.0: one request per connection

    def log_message(self, fmt, *args):
        log.debug("%s %s", self.address_string(), fmt % args)

    do_GET = lambda self: self._dispatch("GET")
    do_POST = lambda self: self._dispatch("POST")
    do_PUT = lambda self: self._dispatch("PUT")
    do_PATCH = lambda self: self._dispatch("PATCH")
    do_DELETE = lambda self: self._dispatch("DELETE")

    # ---- plumbing ------------------------------------------------------
    @property
    def app(self) -> App:
        return self.server.app

    def _send(self, status, body: bytes, ctype, headers=None):
        self.send_response(status)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        for k, v in {"Cache-Control": "no-store", "X-Content-Type-Options": "nosniff", "X-Frame-Options": "DENY",
                     "Referrer-Policy": "no-referrer", **(headers or {})}.items():
            self.send_header(k, v)
        self.end_headers()
        self.wfile.write(body)

    def _json(self, obj, status=200, headers=None):
        self._send(status, json.dumps(obj).encode(), "application/json", headers)

    def _err(self, e: TubeError):
        self._json({"error": {"code": e.code, "message": e.message}}, e.status)

    def _length(self) -> int:
        n = self.headers.get("Content-Length") or "0"
        if not re.fullmatch(r"[0-9]{1,15}", n):  # a negative length would read without limit
            raise TubeError("bad_request", "Bad Content-Length.")
        return int(n)

    def _body(self) -> dict:
        n = self._length()
        if n > 65536:
            raise TubeError("too_large", "Request body too large.", 413)
        try:
            data = json.loads(self.rfile.read(n) or b"{}")
        except ValueError:
            raise TubeError("bad_json", "Request body isn't valid JSON.")
        if not isinstance(data, dict):
            raise TubeError("bad_json", "Request body must be a JSON object.")
        return data

    def _static(self, name):
        body, etag, policy = self.app.static[name]
        headers = {"ETag": etag, "Cache-Control": "no-cache", "Content-Security-Policy": policy}
        if self.headers.get("If-None-Match") == etag:
            return self._send(304, b"", "text/html", headers)
        self._send(200, body, "text/html; charset=utf-8", headers)

    def _lan_ok(self) -> bool:
        ip = ipaddress.ip_address(self.client_address[0].split("%")[0])
        if ip.version == 6 and ip.ipv4_mapped:
            ip = ip.ipv4_mapped
        return ip.is_private or ip.is_loopback or ip.is_link_local

    def _token(self) -> str:
        """The sign-in token from the cookie, or "" if there isn't a valid one."""
        try:
            c = http.cookies.SimpleCookie(self.headers.get("Cookie", ""))
        except http.cookies.CookieError:
            return ""
        return c[COOKIE].value if COOKIE in c and self.app.token_ok(c[COOKIE].value) else ""

    def _dispatch(self, method):
        try:
            if self.app.cfg["lan_only"] and not self._lan_ok():
                raise TubeError("forbidden", "This device only accepts connections from the local network.", 403)
            path = urllib.parse.urlparse(self.path).path
            if method == "GET" and path == "/login":
                return self._static("login.html")
            if method == "POST" and path == "/api/login":
                return self.h_login()
            token = self._token()
            if not token:
                if method == "GET" and not path.startswith("/api/"):
                    return self._send(302, b"", "text/plain", {"Location": "/login"})
                raise TubeError("unauthorized", "Sign in required.", 401)
            if method != "GET" and self.headers.get("X-Requested-With") != "tube":
                raise TubeError("forbidden", "Missing X-Requested-With header.", 403)
            try:
                self.app.admit(token)
            except TubeError:
                if method == "GET" and not path.startswith("/api/"):
                    return self._send(302, b"", "text/plain", {"Location": "/login?full"})
                raise
            if method == "GET" and path in ("/", "/index.html"):
                return self._static("index.html")
            for m, rx, name in ROUTES:
                if m == method:
                    match = re.match(rx, path)
                    if match:
                        return getattr(self, "h_" + name)(*match.groups())
            raise TubeError("not_found", "No such endpoint.", 404)
        except TubeError as e:
            self._err(e)
        except (BrokenPipeError, ConnectionResetError, socket.timeout):
            pass
        except Exception:
            log.exception("unhandled error")
            self._err(TubeError("server_error", "Something went wrong on the Pi. Check the service log.", 500))

    # ---- auth ----------------------------------------------------------
    def h_login(self):
        if self.app.cfg["password"] in DEFAULT_PASSWORDS:
            raise TubeError("set_password", 'Set a password first: change "password" in /etc/tube/config.json '
                            "and restart tube. The example password can't be used to sign in.", 403)
        ip = self.client_address[0]
        now = time.time()
        recent = [t for t in self.app.failures.get(ip, []) if now - t < 300]
        if len(recent) >= 8:
            raise TubeError("rate_limited", "Too many wrong passwords. Wait a few minutes and try again.", 429)
        given = str(self._body().get("password", "")).encode()
        if not hmac.compare_digest(given, self.app.cfg["password"].encode()):
            recent.append(now)
            if len(self.app.failures) > 256:  # forget stale addresses so the table can't grow without end
                self.app.failures = {k: v for k, v in self.app.failures.items() if v and now - v[-1] < 300}
            self.app.failures[ip] = recent
            raise TubeError("bad_password", "Wrong password.", 401)
        self.app.failures.pop(ip, None)
        self._json({"ok": True}, headers={"Set-Cookie": self.app.sign_in(self._token())})

    # ---- read endpoints ------------------------------------------------
    def h_status(self):
        self._json(self.app.controller.status())

    def h_state(self):
        """Everything the panel polls, in one request (cheaper for the Pi than several)."""
        a = self.app
        progress = self._progress()
        self._json({"status": a.controller.status(),
                    "clips": [a.library.public_clip(c, progress) for c in a.store.clips()]})

    def h_clips(self):
        progress = self._progress()
        self._json({"clips": [self.app.library.public_clip(c, progress) for c in self.app.store.clips()]})

    def _progress(self) -> dict:
        return {j["clip_id"]: {"state": j["state"], "progress": j["progress"], "copy": j["copy"]}
                for j in self.app.library.jobs.active()}

    def h_storage(self):
        a = self.app
        d, root = a.library.active_cache()
        self._json({"roots": a.storage.report(a.store.clips()),
                    "cache": {"used": a.library.cache_usage(), "max": int(float(a.cfg["cache"]["max_gb"]) * 1024 ** 3),
                              "cap": a.library.cache_cap(), "dir": d, "drive": root.name if root else None},
                    "max_upload": int(float(a.cfg["max_upload_gb"]) * 1024 ** 3)})

    def h_jobs(self):
        self._json({"jobs": self.app.library.jobs.active()})

    def h_clip_thumb(self, clip_id):
        p = self.app.library.thumb_path(clip_id)
        if not os.path.exists(p):
            raise TubeError("not_found", "No thumbnail yet.", 404)
        with open(p, "rb") as f:
            self._send(200, f.read(), "image/jpeg", {"Cache-Control": "private, max-age=86400"})

    # ---- effects -------------------------------------------------------
    def h_effects_get(self):
        dial = effects.knob_effects(self.app.cfg)
        self._json({"catalog": effects.catalog(dial), "knob_effects": dial,
                    **self.app.controller.effects.settings()})

    def h_effects_put(self):
        self.app.controller.effects.update(self._body())
        self.h_effects_get()

    # ---- uploads -------------------------------------------------------
    def h_upload_check(self):
        b = self._body()
        up = self.app.library.begin_upload(str(b.get("name", "")), b.get("size"))
        self._json({"upload_id": up.id, "storage": up.res.root.name})

    def h_upload_put(self, upload_id):
        up = self.app.library.uploads.get(upload_id)
        if not up or up.started:
            raise TubeError("not_found", "That upload isn't expected (it may have expired). Try again.", 404)
        self.connection.settimeout(120)
        token = self._token()
        self.app.heard_from(token, float("inf"))  # keeps its place for the whole upload, even in a background tab
        try:
            clip = self.app.library.receive(up, self.rfile, self._length())
        finally:
            self.app.heard_from(token, time.monotonic())
        self._json({"clip_id": clip["id"]}, 201)

    def h_upload_delete(self, upload_id):
        self.app.library.abort_upload(upload_id)
        self._json({"ok": True})

    def h_jobs_cancel_all(self):
        self._json({"canceled": self.app.library.cancel_all()})

    # ---- clips ---------------------------------------------------------
    def h_youtube_add(self):
        clip = self.app.library.add_youtube(str(self._body().get("url", "")))
        self._json({"clip_id": clip["id"]}, 201)

    def h_clips_order(self):
        ids = self._body().get("ids")
        if not isinstance(ids, list) or not all(isinstance(i, str) for i in ids):
            raise TubeError("bad_order", "ids must be a list of clip ids.")
        self.app.store.reorder(ids)
        self._json({"ok": True})

    def h_clip_patch(self, clip_id):
        b = self._body()
        fields = {}
        if "name" in b:
            name = str(b["name"]).strip()
            if not name:
                raise TubeError("bad_name", "A clip needs a name.")
            fields["name"] = name[:80]
        if "selected" in b:
            if not isinstance(b["selected"], bool):
                raise TubeError("bad_selection", "selected must be true or false.")
            fields["selected"] = b["selected"]
        if not fields:
            raise TubeError("bad_request", "Nothing to change.")
        if not self.app.store.update(clip_id, **fields):
            raise TubeError("not_found", "That clip no longer exists.", 404)
        if "selected" in fields:
            self.app.controller.on_selection_changed()
        self._json({"ok": True})

    def h_clips_selection(self):
        v = self._body().get("selected")
        if not isinstance(v, bool):
            raise TubeError("bad_selection", "selected must be true (select all) or false (deselect all).")
        self.app.store.select_all(v)
        self.app.controller.on_selection_changed()
        self._json({"ok": True})

    def h_clip_delete(self, clip_id):
        self.app.library.delete(clip_id)
        self._json({"ok": True})

    def h_clip_play(self, clip_id):
        self.app.controller.play_clip(clip_id)
        self._json({"ok": True})

    # ---- playback / schedule / settings ---------------------------------
    def h_playback_get(self):
        self._json({"playback": self.app.store.state()["playback"]})

    def h_playback_put(self):
        self._json({"playback": self.app.controller.set_playback(self._body())})

    def h_playback_skip(self):
        self.app.controller.skip()
        self._json({"ok": True})

    def h_schedule_get(self):
        sc = self.app.scheduler
        self._json({"schedule": sc.get(), "clock": sc.clock_info()})

    def h_schedule_put(self):
        self.app.scheduler.update(self._body())
        self.h_schedule_get()

    def h_settings_get(self):
        self._json(self.app.settings.describe())

    def h_settings_put(self):
        self._json(self.app.settings.update(self._body().get("changes")))

    def h_settings_reset(self, key):
        self._json(self.app.settings.reset(key))

    def h_password(self):
        b = self._body()
        self.app.settings.change_password(str(b.get("current", "")), str(b.get("new", "")))
        # Every other device is signed out; this one gets a fresh cookie.
        self._json({"ok": True}, headers={"Set-Cookie": self.app.sign_in()})

    def h_restart(self):
        self._json({"ok": True, "message": "Restarting. The panel will be back in a few seconds."})
        after(0.5, lambda: os.kill(os.getpid(), signal.SIGTERM))  # systemd starts it again

    # ---- control -------------------------------------------------------
    def h_knob(self, direction):
        self.app.controller.knob_step(1 if direction == "next" else -1)
        self._json({"ok": True})

    def h_power(self):
        state = self._body().get("state")
        if state == "sleep":
            self.app.controller.sleep()
        elif state == "wake":
            self.app.controller.wake()
        else:
            raise TubeError("bad_state", 'state must be "sleep" or "wake".')
        self._json(self.app.controller.status())

    def h_screen_preview(self):
        """Shows picture-fit values on the TV without saving them (the sliders in Settings)."""
        body = self._body()
        fit = {k: body[k] for k in FIT_KEYS
               if isinstance(body.get(k), (int, float)) and not isinstance(body.get(k), bool)}
        if not fit:
            raise TubeError("bad_settings", "Nothing to preview.")
        self.app.controller.preview_fit(fit)
        self._json({"ok": True})


def make_server(app: App) -> ThreadingHTTPServer:
    class Server(ThreadingHTTPServer):
        daemon_threads = True
        request_queue_size = 16
        open = threading.BoundedSemaphore(MAX_OPEN)

        def process_request(self, request, client_address):
            if not self.open.acquire(blocking=False):
                return self.shutdown_request(request)
            try:
                super().process_request(request, client_address)
            except BaseException:
                self.open.release()
                raise

        def process_request_thread(self, request, client_address):
            try:
                super().process_request_thread(request, client_address)
            finally:
                self.open.release()

    srv = Server((app.cfg["bind"], app.cfg["port"]), Handler)
    srv.app = app
    app.shutdown = srv.shutdown
    return srv
