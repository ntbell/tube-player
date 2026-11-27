from __future__ import annotations

import errno
import logging
import os
import time

from . import media, youtube
from .jobs import Job, JobQueue
from .storage import Storage
from .store import Store
from .util import Canceled, TubeError, fmt_bytes, new_id

log = logging.getLogger("tube.library")
GB = 1024 ** 3


class Upload:
    def __init__(self, name: str, size: int, res):
        self.id = new_id()
        self.clip_id = new_id()
        self.name = name
        self.size = size
        self.res = res
        self.received = 0
        self.cancelled = False
        self.started = False
        self.created = time.time()


class Library:
    def __init__(self, cfg: dict, store: Store, storage: Storage):
        self.cfg = cfg
        self.store = store
        self.storage = storage
        self.uploads: dict[str, Upload] = {}
        self.on_ready = None          # callback(clip)
        self.on_before_remove = None  # callback(clip_id)
        self.thumbs_dir = os.path.join(cfg["data_dir"], "thumbs")
        os.makedirs(self.thumbs_dir, exist_ok=True)
        self.jobs = JobQueue(self._run_job, self._cleanup_waiting)

    # ---- YouTube cache -------------------------------------------------
    def cache_dirs(self) -> list:
        d = self.cfg["cache"].get("dir")
        return [d] if d else [os.path.join(r.path, "cache") for r in self.storage.roots]

    def active_cache(self):
        """(directory, storage root or None). Default: a cache folder on the first drive that's available."""
        d = self.cfg["cache"].get("dir")
        if d:
            os.makedirs(d, exist_ok=True)
            return d, None
        for r in self.storage.roots:
            if self.storage.status(r)["available"]:
                d = os.path.join(r.path, "cache")
                os.makedirs(d, exist_ok=True)
                return d, r
        d = os.path.join(self.cfg["data_dir"], "cache")
        os.makedirs(d, exist_ok=True)
        return d, None

    def cache_dir(self) -> str:
        return self.active_cache()[0]

    def cached_path(self, vid: str):
        for d in self.cache_dirs():
            p = youtube.cached_path(d, vid)
            if p:
                return p
        return None

    def cache_usage(self) -> int:
        return sum(youtube.cache_usage(d) for d in self.cache_dirs())

    def cache_cap(self) -> int:
        """The configured cap, trimmed so the cache never eats into a drive's reserved free space."""
        configured = int(float(self.cfg["cache"]["max_gb"]) * GB)
        d, root = self.active_cache()
        if root is None:
            return configured
        usable = self.storage.status(root)["free"] + youtube.cache_usage(d) - root.min_free
        return max(0, min(configured, usable))

    # ---- helpers -------------------------------------------------------
    def clip_path(self, clip: dict) -> str | None:
        if clip.get("type") == "youtube":
            return self.cached_path(clip["yt_id"])
        root = self.storage.by_name(clip.get("root", ""))
        if not root or not clip.get("file"):
            return None
        return os.path.join(root.clips_dir, clip["file"])

    def thumb_path(self, clip_id: str) -> str:
        return os.path.join(self.thumbs_dir, clip_id + ".jpg")

    def is_playable(self, clip: dict) -> bool:
        if clip.get("status") != "ready":
            return False
        if clip.get("type") == "youtube":
            return True
        p = self.clip_path(clip)
        return bool(p and os.path.exists(p))

    def public_clip(self, clip: dict, progress: dict) -> dict:
        tp = self.thumb_path(clip["id"])
        size, root, cached = clip.get("size"), clip.get("root"), None
        if clip.get("type") == "youtube":  # once downloaded, report the cached file like an upload
            p = self.cached_path(clip["yt_id"])
            cached = bool(p)
            if p:
                size = os.path.getsize(p)
                root = next((r.name for r in self.storage.roots if p.startswith(os.path.join(r.path, ""))), None)
        return {
            "id": clip["id"], "name": clip["name"], "type": clip.get("type", "file"),
            "status": clip["status"], "error": clip.get("error"), "selected": clip.get("selected", True),
            "size": size, "duration": clip.get("duration"), "root": root, "cached": cached,
            "added": clip.get("added"), "youtube_url": clip.get("yt_url"),
            "available": self.is_playable(clip), "progress": progress.get(clip["id"]),
            "thumb": f"/api/clips/{clip['id']}/thumb?v={int(os.path.getmtime(tp))}" if os.path.exists(tp) else None,
        }

    def recover(self):
        """After a power cut: mark interrupted conversions failed and sweep leftovers."""
        for c in self.store.clips():
            if c["status"] in ("queued", "processing"):
                self.store.update(c["id"], status="failed",
                                  error="The Pi restarted during conversion. Upload this clip again.")
        for r in self.storage.roots:
            if not self.storage.status(r)["available"]:
                continue
            for d in (r.incoming_dir, r.clips_dir):
                for f in os.listdir(d):
                    if f.endswith((".upload", ".part")):
                        try:
                            os.remove(os.path.join(d, f))
                        except OSError:
                            pass

    # ---- uploads -------------------------------------------------------
    def begin_upload(self, name: str, size) -> Upload:
        now = time.time()
        for u in [u for u in self.uploads.values() if not u.started and now - u.created > 900]:
            self.abort_upload(u.id)
        name = (name or "clip").strip() or "clip"
        if not isinstance(size, int) or size <= 0:
            raise TubeError("empty_file", f"{name} is empty.")
        limit = int(float(self.cfg["max_upload_gb"]) * GB)
        if size > limit:
            raise TubeError("file_too_large",
                            f"{name} is {fmt_bytes(size)}; the maximum is {fmt_bytes(limit)} per file.", 413)
        res = self.storage.reserve(size, min(size, GB))
        up = Upload(name, size, res)
        self.uploads[up.id] = up
        return up

    def abort_upload(self, upload_id: str):
        up = self.uploads.pop(upload_id, None)
        if up:
            up.cancelled = True
            if not up.started:
                self.storage.release(up.res)

    def receive(self, up: Upload, rfile, content_length: int) -> dict:
        if content_length != up.size:
            self._drop_upload(up)
            raise TubeError("size_mismatch", "The upload size didn't match what was announced.")
        up.started = True
        path = os.path.join(up.res.root.incoming_dir, up.clip_id + ".upload")
        try:
            with open(path, "wb") as f:
                remaining = up.size
                while remaining > 0:
                    if up.cancelled:
                        raise Canceled()
                    chunk = rfile.read(min(1 << 20, remaining))
                    if not chunk:
                        break
                    f.write(chunk)
                    remaining -= len(chunk)
                    up.received += len(chunk)
        except Canceled:
            self._drop_upload(up, path)
            raise TubeError("canceled", "Upload canceled.", 499)
        except OSError as e:
            self._drop_upload(up, path)
            if e.errno == errno.ENOSPC:
                raise TubeError("no_space", f"The drive filled up while uploading {up.name}.", 507)
            raise TubeError("upload_failed", f"Couldn't read the upload: {e}", 400)
        if up.received != up.size:
            self._drop_upload(up, path)
            raise TubeError("incomplete", f"Upload of {up.name} stopped early "
                            f"({fmt_bytes(up.received)} of {fmt_bytes(up.size)}). Try again.")
        up.res.upload = 0  # the bytes now exist on disk
        self.uploads.pop(up.id, None)
        stem = os.path.splitext(os.path.basename(up.name))[0].strip() or "clip"
        clip = {"id": up.clip_id, "name": stem[:80], "type": "file", "status": "queued",
                "root": up.res.root.name, "file": up.clip_id + ".mp4", "size": None,
                "duration": None, "error": None, "selected": True, "added": time.time()}
        self.store.add(clip)
        self.jobs.submit(Job(clip["id"], path, up.res))
        return clip

    def _drop_upload(self, up: Upload, path: str | None = None):
        self.uploads.pop(up.id, None)
        if path:
            try:
                os.remove(path)
            except OSError:
                pass
        self.storage.release(up.res)

    # ---- conversion ----------------------------------------------------
    def _run_job(self, job: Job):
        clip = self.store.get(job.clip_id)
        if clip is None:
            self._finish(job)
            return
        root = self.storage.by_name(clip["root"])
        dst = os.path.join(root.clips_dir, clip["file"])
        tmp = dst + ".part"
        ready = False
        try:
            self.store.update(clip["id"], status="processing")
            info = media.probe(job.src, self.cfg)
            job.copy = not job.no_copy and media.can_copy(info, self.cfg["transcode"])
            copied = media.convert(job.src, tmp, info, self.cfg, lambda p: setattr(job, "progress", p), job.cancel,
                                   allow_copy=not job.no_copy)
            if copied:
                log.info("%s is already in the screen format: copied, not converted", clip["name"])
            os.replace(tmp, dst)
            self.store.update(clip["id"], copied=copied)
            try:
                media.make_thumbnail(dst, self.thumb_path(clip["id"]), info["duration"], self.cfg)
            except TubeError as e:
                log.warning("%s", e.message)
            self.store.update(clip["id"], status="ready", size=os.path.getsize(dst),
                              duration=info["duration"], error=None)
            ready = True
        except Canceled:
            self._remove(tmp, dst, self.thumb_path(clip["id"]))
            self.store.delete(clip["id"])
        except TubeError as e:
            self._remove(tmp, dst)
            self.store.update(clip["id"], status="failed", error=e.message)
        except Exception as e:
            log.exception("conversion crashed")
            self._remove(tmp, dst)
            self.store.update(clip["id"], status="failed", error=f"Unexpected error: {e}")
        finally:
            self._finish(job)
        if ready and self.on_ready:
            self.on_ready(self.store.get(clip["id"]))

    def reconvert(self, clip_id: str) -> bool:
        """A clip that was copied (not converted) failed to play: convert it properly. Only once per
        clip (the converted file isn't marked copied), so a bad file can't loop."""
        clip = self.store.get(clip_id)
        if not clip or clip.get("type", "file") != "file" or not clip.get("copied") or clip.get("status") != "ready":
            return False
        root = self.storage.by_name(clip.get("root", ""))
        src = self.clip_path(clip)
        if not root or not src or not os.path.exists(src):
            return False
        incoming = os.path.join(root.incoming_dir, clip_id + ".upload")
        try:
            os.replace(src, incoming)  # same drive: instant
        except OSError as e:
            log.warning("couldn't queue %s for conversion: %s", clip["name"], e)
            return False
        log.warning("%s was copied but didn't play: converting it now", clip["name"])
        self.store.update(clip_id, status="queued", copied=False, error=None)
        job = Job(clip_id, incoming, None)
        job.no_copy = True
        self.jobs.submit(job)
        return True

    def _finish(self, job: Job):
        self._remove(job.src)
        self.storage.release(job.reservation)

    def _cleanup_waiting(self, job: Job):
        self._finish(job)
        self.store.delete(job.clip_id)

    @staticmethod
    def _remove(*paths):
        for p in paths:
            try:
                os.remove(p)
            except OSError:
                pass

    # ---- youtube -------------------------------------------------------
    def add_youtube(self, url: str) -> dict:
        url = youtube.normalize(url)
        info = youtube.fetch_info(url, self.cfg)
        if any(c.get("yt_id") == info["id"] for c in self.store.clips()):
            raise TubeError("duplicate", f"“{info['title']}” is already in your list.", 409)
        clip = {"id": new_id(), "name": info["title"][:80], "type": "youtube", "status": "ready",
                "yt_id": info["id"], "yt_url": url, "duration": info["duration"], "size": None,
                "root": None, "file": None, "error": None, "selected": True, "added": time.time()}
        youtube.fetch_thumbnail(info.get("thumbnail"), self.thumb_path(clip["id"]))
        self.store.add(clip)
        if self.on_ready:
            self.on_ready(clip)
        return clip

    # ---- removal -------------------------------------------------------
    def delete(self, clip_id: str):
        clip = self.store.get(clip_id)
        if clip is None:
            raise TubeError("not_found", "That clip no longer exists.", 404)
        if clip["status"] in ("queued", "processing") and self.jobs.cancel_clip(clip_id):
            return
        if self.on_before_remove:
            self.on_before_remove(clip_id)
        if clip.get("type") == "youtube":
            p = self.cached_path(clip["yt_id"])
            self._remove(*([p] if p else []))
        else:
            p = self.clip_path(clip)
            self._remove(*([p] if p else []))
        self._remove(self.thumb_path(clip_id))
        self.store.delete(clip_id)

    def cancel_all(self) -> int:
        n = self.jobs.cancel_all()
        for up in list(self.uploads.values()):
            self.abort_upload(up.id)
            n += 1
        return n
