"""Camd's board recording: rows.jsonl and the saved PNGs under <board_dir>/<name>/.

BoardRecorder owns the recording's state (the current dict, its rows file) and the PNG writer thread
behind a queue: the detector never waits on a PNG, a full queue drops the image (counted, the row says
no image). Camd admits a recording (validation, the dead and calibration refusals) and passes the output
dir, camera info and target info to `start`; a frame that finds its recording expired reports it through
the `on_expired` callable Camd gives the recorder, which ends that recording and settles the profile.
The recorder's clock is the one Camd captured at construction (the stdlib time module, or a test's fake
standing in for it), so patching camd.time before constructing Camd covers recording again.
"""

from __future__ import annotations

import json
import queue
import threading
import time
from collections.abc import Callable
from pathlib import Path
from typing import Protocol

import cv2
import numpy as np

from hwc.ops import durable

IMG_EVERY = 0.5  # s between saved images in mode=plate
LENS_MIN = 20  # corners a lens-mode frame needs to be kept
PNG_QUEUE = 16  # saved images waiting for the writer thread (#491): a full queue drops the image (png_dropped), the detector never waits on a PNG


class Clock(Protocol):
    """The three clock reads recording makes; the stdlib time module is one, a test's fake is another."""

    def monotonic(self, /) -> float: ...
    def time(self, /) -> float: ...
    def strftime(self, format: str, /) -> str: ...


class Busy(RuntimeError):
    """A board recording is running, or the name is taken (Camd translates it to its own Busy)."""


class BoardRecorder:
    """One board recording at a time: its rows file, its saved images and the counts health() reports."""

    def __init__(self, t0: float, on_expired: Callable[[dict], str | None], clock: Clock = time):
        self.t0, self.on_expired, self.clock = t0, on_expired, clock
        self.lock = threading.Lock()  # guards the recording, the queue's counts and the writer's count
        self.rec: dict | None = None
        self.png_q: queue.Queue = queue.Queue(maxsize=PNG_QUEUE)  # (path, image) for the writer thread
        self.png_dropped = self.png_failed = 0  # saved images dropped (queue full) and not written (the writer's error)
        threading.Thread(target=self._png_writer, daemon=True, name="png").start()

    def start(
        self, name: str, mode: str, seconds: float, *, out_dir: Path, camera_info: dict, target_info: dict
    ) -> Path:
        """Create <out_dir>/<name>/ (its info file and its rows file) and make it current. Raises Busy: one recording
        at a time, and recordings are never overwritten."""
        with self.lock:
            if self.rec:
                raise Busy(f"recording {self.rec['name']}: stop it first")
            d = out_dir / name
            if d.exists():
                raise Busy(f"{d} exists: choose another name (recordings are never overwritten)")
            d.mkdir(parents=True)
            info = {
                "name": name,
                "mode": mode,
                "seconds": seconds,
                "started": self.clock.strftime("%Y-%m-%d %H:%M:%S"),
                "camera": camera_info,
                "target": target_info,
            }
            durable.replace_file(d / "info.json", json.dumps(info, indent=1).encode())
            self.rec = {
                "name": name,
                "mode": mode,
                "dir": d,
                "fh": open(d / "rows.jsonl", "w"),
                "count": 0,
                "last_img": -1e9,
                "until": self.clock.monotonic() + seconds,
            }
        return d

    def log_frame(self, img: np.ndarray, t: float, ids: np.ndarray, px: np.ndarray, sids=None, spx=None) -> None:
        """One detected frame's row (and its image, when due): nothing without a recording; an expired
        recording is ended through on_expired, never by a frame of a newer one."""
        with self.lock:
            r = self.rec
        if r is None:
            return
        if self.clock.monotonic() > r["until"]:
            self.on_expired(r)
            return
        with self.lock:
            if self.rec is not r:
                return
            k = r["count"]
            save = (len(ids) >= LENS_MIN) if r["mode"] == "lens" else (t - r["last_img"] >= IMG_EVERY)
            name = f"{k:06d}.png" if save else None
            if save:
                try:
                    self.png_q.put_nowait((str(r["dir"] / name), img))
                    r["last_img"] = t
                except queue.Full:  # the writer is behind: the row says no image (img null), png_dropped counts it
                    self.png_dropped += 1
                    name = None
            wall = self.clock.time() - (
                self.clock.monotonic() - t
            )  # the grab on the wall clock: the host's run ticks are on it
            row = {
                "k": k,
                "mono": round(t, 6),
                "t": round(t - self.t0, 4),
                "wall": round(wall, 4),
                "ids": ids.tolist(),
                "px": np.round(px, 3).tolist(),
                "sids": [] if sids is None else sids.tolist(),
                "spx": [] if spx is None else np.round(spx, 3).tolist(),
                "img": name,
            }
            r["fh"].write(json.dumps(row) + "\n")
            r["count"] = k + 1

    def stop(self, expected: dict | None = None) -> str | None:
        """End the current recording (only `expected`, when given), closing its rows file."""
        with self.lock:
            if self.rec is None or (expected is not None and self.rec is not expected):
                return None
            r, self.rec = self.rec, None
        r["fh"].close()
        return f"{r['dir']}: {r['count']} frames"

    def _png_writer(self) -> None:
        """The saved images are written here, not on the detector thread (#491: the detector wrote each PNG under its lock). A write that fails
        is counted (png_failed); the writer goes on."""
        while True:
            path, img = self.png_q.get()
            try:
                ok = cv2.imwrite(path, img, [cv2.IMWRITE_PNG_COMPRESSION, 1])
            except Exception:  # noqa: BLE001 -- one image lost is counted; the writer goes on
                ok = False
            if not ok:
                with self.lock:
                    self.png_failed += 1
