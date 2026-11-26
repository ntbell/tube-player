from __future__ import annotations

import os
import shutil
import threading

from .util import TubeError, fmt_bytes

GB = 1024 ** 3


class Root:
    def __init__(self, d: dict):
        self.name = d["name"]
        self.path = d["path"]
        self.min_free = int(float(d.get("min_free_gb", 0)) * GB)
        self.mount_point = d.get("mount_point")

    @property
    def clips_dir(self) -> str:
        return os.path.join(self.path, "clips")

    @property
    def incoming_dir(self) -> str:
        return os.path.join(self.path, "incoming")


class Reservation:
    """Space promised to an upload (`upload`) and its converted output (`out`)."""

    def __init__(self, root: Root, upload: int, out: int):
        self.root = root
        self.upload = upload
        self.out = out


class Storage:
    def __init__(self, cfg: dict):
        self.roots = [Root(d) for d in cfg["storage"]]
        self._lock = threading.Lock()
        self._res: list[Reservation] = []

    def by_name(self, name: str) -> Root | None:
        return next((r for r in self.roots if r.name == name), None)

    def status(self, r: Root) -> dict:
        if r.mount_point and not os.path.ismount(r.mount_point):
            return {"available": False, "reason": f"drive not mounted at {r.mount_point}"}
        try:
            os.makedirs(r.clips_dir, exist_ok=True)
            os.makedirs(r.incoming_dir, exist_ok=True)
            du = shutil.disk_usage(r.path)
        except OSError as e:
            return {"available": False, "reason": f"can't use {r.path}: {e.strerror}"}
        return {"available": True, "free": du.free, "total": du.total}

    def _reserved(self, r: Root) -> int:
        return sum(x.upload + x.out for x in self._res if x.root is r)

    def reserve(self, upload: int, out: int) -> Reservation:
        need = upload + out
        notes = []
        with self._lock:
            for r in self.roots:
                st = self.status(r)
                if not st["available"]:
                    notes.append(f"{r.name}: {st['reason']}")
                    continue
                usable = st["free"] - self._reserved(r) - r.min_free
                if usable >= need:
                    res = Reservation(r, upload, out)
                    self._res.append(res)
                    return res
                notes.append(
                    f"{r.name}: {fmt_bytes(max(usable, 0))} usable "
                    f"({fmt_bytes(st['free'])} free, {fmt_bytes(r.min_free)} kept free)")
        raise TubeError(
            "no_space",
            f"Not enough space for this file (needs about {fmt_bytes(need)} including conversion). "
            + "; ".join(notes) + ".", 507)

    def release(self, res: Reservation | None):
        if res is None:
            return
        with self._lock:
            if res in self._res:
                self._res.remove(res)

    def report(self, clips: list) -> list:
        out = []
        for r in self.roots:
            st = self.status(r)
            mine = [c for c in clips if c.get("type") == "file" and c.get("root") == r.name]
            with self._lock:
                reserved = self._reserved(r)
            out.append({
                "name": r.name, "path": r.path, "available": st["available"],
                "reason": st.get("reason"), "total": st.get("total"), "free": st.get("free"),
                "min_free": r.min_free, "reserved": reserved,
                "clips_bytes": sum(c.get("size") or 0 for c in mine), "clip_count": len(mine),
            })
        return out
