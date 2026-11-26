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


def ipc_command(sock_path: str, command: list, timeout: float = 4.0, connect_wait: float = 0.0, rid: int = 1):
    """Send one command to mpv's IPC socket and return its reply data."""
    deadline = time.time() + connect_wait
    while True:
        s = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        try:
            s.connect(sock_path)
            break
        except OSError as e:
            s.close()
            if time.time() >= deadline:
                raise PlayerError(f"mpv isn't answering on {sock_path} ({e.strerror})")
            time.sleep(0.2)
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
                        raise PlayerError(f"mpv: {msg.get('error')}")
                    return msg.get("data")
        raise PlayerTimeout(f"mpv didn't answer in time ({timeout:g} s)")
    finally:
        s.close()


class MockPlayer:
    """Records calls instead of playing anything (desktop development and tests)."""

    def __init__(self):
        self.calls: list = []
        self.file = None
        self.shader = None
        self.loops = None
        self.on_end = None  # callback(reason): "eof" or "error"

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

    def stop(self):
        self.file = None
        self.calls.append(("stop",))

    def set_shader(self, path):
        self.shader = path
        self.calls.append(("shader", path))

    def alive(self):
        return True

    def shutdown(self):
        pass


class MpvPlayer:
    """Keeps one mpv running (idle, black, fullscreen) and drives it over its IPC socket."""

    def __init__(self, cfg: dict):
        pc = cfg["player"]
        self.mpv = pc["mpv_path"]
        self.sock = pc["socket"]
        self.extra = list(pc.get("extra_args", []))
        self.pc = pc  # read live, so Settings changes (like the timeout) apply immediately
        self._lock = threading.RLock()
        self._rid = 0
        self._proc = None
        self._file = None
        self._loops = None
        self._shader = None
        self._closing = False
        self.on_end = None  # callback(reason): "eof" or "error"
        self._start()
        threading.Thread(target=self._watch, daemon=True, name="mpv-watch").start()
        threading.Thread(target=self._events, daemon=True, name="mpv-events").start()

    def _start(self):
        os.makedirs(os.path.dirname(self.sock), exist_ok=True)
        try:
            os.unlink(self.sock)
        except FileNotFoundError:
            pass
        args = [self.mpv, "--idle=yes", "--force-window=yes", "--no-audio", "--loop-file=inf", "--fs",
                "--no-osc", "--osd-level=0", "--no-input-default-bindings", "--msg-level=all=warn",
                "--cursor-autohide=always", f"--input-ipc-server={self.sock}", *self.extra]
        log.info("starting mpv: %s", " ".join(args))
        self._proc = subprocess.Popen(args, stdin=subprocess.DEVNULL)

    def _watch(self):
        while not self._closing:
            time.sleep(2)
            if self._proc and self._proc.poll() is not None and not self._closing:
                log.warning("mpv exited (%s); restarting", self._proc.returncode)
                try:
                    self._start()
                    if self._shader:
                        self.set_shader(self._shader)
                    if self._file:
                        self.play(self._file, self._loops)
                except Exception:
                    log.exception("couldn't restore mpv")

    def _events(self):
        """Listens on its own socket for end-of-file events (a clip finished all its loops)."""
        while not self._closing:
            s = None
            try:
                s = self._connect()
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
            except Exception as e:
                log.debug("mpv event listener: %s", e)
            finally:
                if s:
                    s.close()
            time.sleep(1)

    def _connect(self):
        deadline = time.time() + 10
        while True:
            s = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
            try:
                s.connect(self.sock)
                return s
            except OSError:
                s.close()
                if time.time() > deadline:
                    raise PlayerError("mpv isn't answering on " + self.sock)
                time.sleep(0.2)

    def _cmd(self, *command, timeout=4.0):
        with self._lock:
            self._rid += 1
            return ipc_command(self.sock, list(command), timeout, connect_wait=10, rid=self._rid)

    def set_loops(self, loops):
        self.loops = loops
        self.calls.append(("loops", loops))

    def fire_end(self, reason="eof"):
        if self.on_end:
            self.on_end(reason)

    def stop(self):
        self.file = None
        self.calls.append(("stop",))

    def set_shader(self, path):
        self.shader = path
        self.calls.append(("shader", path))

    def alive(self):
        return True

    def shutdown(self):
        pass


class MpvPlayer:
    """Keeps one mpv running (idle, black, fullscreen) and drives it over its IPC socket."""

    def __init__(self, cfg: dict):
        pc = cfg["player"]
        self.mpv = pc["mpv_path"]
        self.sock = pc["socket"]
        self.extra = list(pc.get("extra_args", []))
        self.pc = pc  # read live, so Settings changes (like the timeout) apply immediately
        self._lock = threading.RLock()
        self._rid = 0
        self._proc = None
        self._file = None
        self._loops = None
        self._shader = None
        self._closing = False
        self.on_end = None  # callback(reason): "eof" or "error"
        self._start()
        threading.Thread(target=self._watch, daemon=True, name="mpv-watch").start()
        threading.Thread(target=self._events, daemon=True, name="mpv-events").start()

    def _start(self):
        os.makedirs(os.path.dirname(self.sock), exist_ok=True)
        try:
            os.unlink(self.sock)
        except FileNotFoundError:
            pass
        args = [self.mpv, "--idle=yes", "--force-window=yes", "--no-audio", "--loop-file=inf", "--fs",
                "--no-osc", "--osd-level=0", "--no-input-default-bindings", "--msg-level=all=warn",
                "--cursor-autohide=always", f"--input-ipc-server={self.sock}", *self.extra]
        log.info("starting mpv: %s", " ".join(args))
        self._proc = subprocess.Popen(args, stdin=subprocess.DEVNULL)

    def _watch(self):
        while not self._closing:
            time.sleep(2)
            if self._proc and self._proc.poll() is not None and not self._closing:
                log.warning("mpv exited (%s); restarting", self._proc.returncode)
                try:
                    self._start()
                    if self._shader:
                        self.set_shader(self._shader)
                    if self._file:
                        self.play(self._file, self._loops)
                except Exception:
                    log.exception("couldn't restore mpv")

    def _events(self):
        """Listens on its own socket for end-of-file events (a clip finished all its loops)."""
        while not self._closing:
            s = None
            try:
                s = self._connect()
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
            except Exception as e:
                log.debug("mpv event listener: %s", e)
            finally:
                if s:
                    s.close()
            time.sleep(1)

    def _connect(self):
        deadline = time.time() + 10
        while True:
            s = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
            try:
                s.connect(self.sock)
                return s
            except OSError:
                s.close()
                if time.time() > deadline:
                    raise PlayerError("mpv isn't answering on " + self.sock)
                time.sleep(0.2)

    def _cmd(self, *command, timeout=4.0):
        with self._lock:
            self._rid += 1
            rid = self._rid
            s = self._connect()
            try:
                s.sendall(json.dumps({"command": list(command), "request_id": rid}).encode() + b"\n")
                buf, deadline = b"", time.time() + timeout
                while time.time() < deadline:
                    s.settimeout(max(0.1, deadline - time.time()))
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
                                raise PlayerError(f"mpv: {msg.get('error')}")
                            return msg.get("data")
                raise PlayerError("mpv didn't answer in time")
            finally:
                s.close()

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

    def set_shader(self, path):
        self._shader = path
        # mpv recompiles its video shaders on every change, which can take seconds on a Zero.
        self._cmd("set_property", "glsl-shaders", [path] if path else [],
                  timeout=float(self.pc.get("shader_timeout_s", 30)))

    def alive(self):
        return bool(self._proc and self._proc.poll() is None)

    def shutdown(self):
        self._closing = True
        if self._proc and self._proc.poll() is None:
            self._proc.terminate()


def make_player(cfg: dict):
    return MockPlayer() if cfg["player"]["type"] == "mock" else MpvPlayer(cfg)
