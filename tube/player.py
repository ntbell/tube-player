from __future__ import annotations

import json
import logging
import os
import socket
import subprocess
import threading
import time

log = logging.getLogger("tube.player")


class PlayerError(Exception):
    pass


class PlayerTimeout(PlayerError):
    pass


def connect(sock_path: str, wait: float = 0.0) -> socket.socket:
    """Connects to the renderer's socket, retrying for up to `wait` seconds while it starts."""
    deadline = time.time() + wait
    while True:
        s = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        try:
            s.connect(sock_path)
            return s
        except OSError as e:
            s.close()
            if time.time() >= deadline:
                raise PlayerError(f"the player isn't answering on {sock_path} ({e.strerror})")
            time.sleep(0.2)


def ipc_command(sock_path: str, command: list, timeout: float = 4.0, connect_wait: float = 0.0, rid: int = 1):
    """Sends one command to tube-render's JSON socket and returns its reply data."""
    s = connect(sock_path, connect_wait)
    try:
        s.sendall(json.dumps({"command": command, "request_id": rid}).encode() + b"\n")
        buf, end = b"", time.time() + timeout
        while time.time() < end:
            s.settimeout(max(0.1, end - time.time()))
            try:
                chunk = s.recv(65536)
            except socket.timeout:
                break
            if not chunk:
                break
            buf += chunk
            while b"\n" in buf:
                line, buf = buf.split(b"\n", 1)
                try:
                    msg = json.loads(line)
                except ValueError:
                    continue
                if msg.get("request_id") == rid:
                    if msg.get("error") != "success":
                        raise PlayerError(f"player: {msg.get('error')}")
                    return msg.get("data")
        raise PlayerTimeout(f"the player didn't answer in time ({timeout:g} s)")
    finally:
        s.close()


FIT_KEYS = ("zoom", "stretch", "x", "y", "corner")


class MockPlayer:
    """Records calls instead of playing anything (desktop development and tests)."""

    def __init__(self):
        self.calls: list = []
        self.file = None
        self.effect = None
        self.loops = None
        self.on_end = None  # callback(reason): "eof" or "error"
        self.on_start = None  # callback(): the clip's first frame is on screen

    def play(self, path, loops=None):
        self.file = path
        self.loops = loops
        self.calls.append(("play", path, loops))

    def set_loops(self, loops):
        self.loops = loops
        self.calls.append(("loops", loops))

    def fire_end(self, reason="eof"):
        if self.on_end:
            self.on_end(reason)

    def fire_start(self):
        if self.on_start:
            self.on_start()

    def stop(self):
        self.file = None
        self.calls.append(("stop",))

    def set_effect(self, effect_id):
        self.effect = effect_id
        self.calls.append(("effect", effect_id))

    def set_power(self, on):
        if not on:
            self.file = None
        self.calls.append(("power", on))

    def channel_change(self, static_ms=0, label=None):
        self.calls.append(("channel", static_ms, label))

    def show_clock(self, text, secs):
        self.calls.append(("clock", text, secs))

    def configure_screen(self, screen):
        self.calls.append(("screen", dict(screen)))

    def preview_fit(self, fit):
        self.calls.append(("fit", dict(fit)))

    def alive(self):
        return True

    def shutdown(self):
        pass


class TubePlayer:
    """Keeps tube-render (render/ in this repo) running and drives it over its JSON socket: hardware
    decode, live GPU effects (all precompiled, so switching is instant) and the old-TV touches.
    If it exits it's restarted with the same clip, effect, screen settings and power state."""

    def __init__(self, cfg: dict):
        self.pc = cfg["player"]
        self.sock = self.pc["socket"]
        self._lock = threading.RLock()
        self._rid = 0
        self._proc = None
        self._file = None
        self._loops = None
        self._effect = None
        self._screen = None   # the last configure_screen() values
        self._off = False
        self._closing = False
        self.on_end = None  # callback(reason): "eof" or "error"
        self.on_start = None  # callback(): the clip's first frame is on screen
        self._start()
        threading.Thread(target=self._watch, daemon=True, name="player-watch").start()
        threading.Thread(target=self._events, daemon=True, name="player-events").start()

    def _args(self) -> list:
        pc = self.pc
        args = [pc["render_path"], "--daemon", "--socket", self.sock, "--shaders", pc["render_shaders"]]
        if pc.get("render_mode"):
            args += ["--mode", pc["render_mode"]]
        return args

    def _start(self):
        os.makedirs(os.path.dirname(self.sock), exist_ok=True)
        try:
            os.unlink(self.sock)
        except FileNotFoundError:
            pass
        args = self._args()
        log.info("starting player: %s", " ".join(args))
        self._proc = subprocess.Popen(args, stdin=subprocess.DEVNULL)

    def _watch(self):
        while not self._closing:
            time.sleep(2)
            if self._proc and self._proc.poll() is not None and not self._closing:
                log.warning("player exited (%s); restarting", self._proc.returncode)
                try:
                    self._start()
                    if self._screen:
                        self.configure_screen(self._screen)
                    if self._off:
                        self.set_power(False)
                    if self._effect:
                        self.set_effect(self._effect)
                    if self._file:
                        self.play(self._file, self._loops)
                except Exception:
                    log.exception("couldn't restore the player")

    def _events(self):
        """Listens on its own connection for end-of-file events (a clip finished all its loops)."""
        while not self._closing:
            s = None
            try:
                s = connect(self.sock, 10)
                s.settimeout(None)
                buf = b""
                while not self._closing:
                    chunk = s.recv(65536)
                    if not chunk:
                        break
                    buf += chunk
                    while b"\n" in buf:
                        line, buf = buf.split(b"\n", 1)
                        try:
                            msg = json.loads(line)
                        except ValueError:
                            continue
                        if msg.get("event") == "end-file" and msg.get("reason") in ("eof", "error"):
                            cb = self.on_end
                            if cb:
                                cb(msg["reason"])
                        elif msg.get("event") == "video-start":
                            cb = self.on_start
                            if cb:
                                cb()
            except Exception as e:
                log.debug("player event listener: %s", e)
            finally:
                if s:
                    s.close()
            time.sleep(1)

    def _cmd(self, *command, timeout=4.0):
        with self._lock:
            self._rid += 1
            # At boot the renderer needs a while to compile and warm up every effect before it listens.
            return ipc_command(self.sock, list(command), timeout, connect_wait=30, rid=self._rid)

    def set_loops(self, loops):
        """loops = extra repeats after the first play; None means loop forever."""
        self._loops = loops
        self._cmd("set_property", "loop-file", "inf" if loops is None else ("no" if loops == 0 else int(loops)))

    def play(self, path, loops=None):
        self._file = path
        self.set_loops(loops)
        self._cmd("loadfile", path, "replace")

    def stop(self):
        self._file = None
        self._cmd("stop")

    def set_effect(self, effect_id):
        self._effect = effect_id
        self._cmd("set_property", "effect", effect_id)

    def set_power(self, on):
        """Switches the video signal (most screens then turn their backlight off), animated."""
        self._off = not on
        if not on:
            self._file = None
        self._cmd("set_property", "power", bool(on))

    def channel_change(self, static_ms=0, label=None):
        if static_ms:
            self._cmd("set_property", "static", int(static_ms))
        if label:
            self._cmd("set_property", "label", str(label))

    def show_clock(self, text, secs):
        self._cmd("set_property", "clock", {"text": str(text), "secs": float(secs)})

    def configure_screen(self, screen):
        self._screen = dict(screen)
        self._cmd("set_property", "power-animation", bool(screen.get("power_animation", True)))
        self.preview_fit({k: screen[k] for k in FIT_KEYS if isinstance(screen.get(k), (int, float))})

    def preview_fit(self, fit):
        self._cmd("set_property", "screen-fit", fit)

    def alive(self):
        return bool(self._proc and self._proc.poll() is None)

    def shutdown(self):
        self._closing = True
        if self._proc and self._proc.poll() is None:
            self._proc.terminate()


def make_player(cfg: dict):
    return MockPlayer() if cfg["player"]["type"] == "mock" else TubePlayer(cfg)
