"""Vision calibration (user 11-30), owned by the served machine: how far each leg's reading is from where the camera sees the plate.

One measurement is one still from camd (host/skipmonitor.py acquire: the plate held still over FRAMES frames, each paired with the machine's
crank angles) judged on the board model the calibration store holds (host/visionwork.py, in its own child: the same judge as the skip
monitor). Its row: per leg e_deg = true − read (deg), their rms, the still's reprojection rms_px, the corners seen, and whether the still is
trusted (rms_px ≤ TRUST_PX). A measurement that cannot be judged is a row too, with `why`: the board is not in view (no corner in any frame),
the plate moved (corners, but no still), camd is down, no board model in the store, or the judge failed.

Live: the thread measures back to back (each takes a still's FRAMES frames at 10 Hz and one judge) and the page draws the rows as a timeline.
Off: a measure() asks for one. Rows are kept in memory for the page (ROWS) and appended to visionlog.jsonl (the board's dir) for good. Reading
the camera never drives a motor: the verbs are free (host/verbtable.py cal.vision*).
"""

from __future__ import annotations

import json
import threading
import time
from collections import deque
from pathlib import Path

import numpy as np

from host import paths
from host.calstore import CalStore
from host.skipmonitor import _default_store, acquire
from host.worker import Worker
from ident.skiprule import TRUST_PX

ROWS = 4500  # rows kept for the page: an hour of Live at the ≥ 0.8 s a still takes (FRAMES at 10 Hz); every row is also in the log
LOG = "visionlog.jsonl"
IDLE = 0.2  # s: the thread's wait while nothing is asked


class VisionCal:
    def __init__(self, live, rig: dict, store_path: str | None = None, log_dir: Path | None = None, worker=None):
        self.live = live
        self.store_path = store_path or str(_default_store())
        self.log = (log_dir or paths.board_dir()) / LOG
        self.on = False
        self.busy = False  # a measurement is being taken
        self.rows: deque[dict] = deque(maxlen=ROWS)
        self._asked = threading.Event()
        self._stop = threading.Event()
        self._rig, self._worker = rig, worker  # the judge child starts at the first still (its model build costs seconds)
        self._thread = threading.Thread(target=self._run, name="real-vision", daemon=True)

    def start(self) -> None:
        self._thread.start()

    def stop(self) -> None:
        self._stop.set()
        self._asked.set()
        if self._worker is not None:
            self._worker.close()

    def set_live(self, on: bool) -> None:
        self.on = bool(on)
        if self.on:
            self._asked.set()

    def measure(self) -> None:
        """One measurement, taken on the thread (the page reads it with snapshot: busy, then the row)."""
        self._asked.set()

    def snapshot(self, since: float | None = None) -> dict:
        rows = [r for r in list(self.rows) if since is None or r["at"] > since]
        return {"live": self.on, "busy": self.busy or self._asked.is_set(), "last": self.rows[-1] if self.rows else None, "rows": rows,
                "trust_px": TRUST_PX}

    def _run(self) -> None:
        while not self._stop.is_set():
            if not (self.on or self._asked.wait(IDLE)):
                continue
            self._asked.clear()
            if self._stop.is_set():
                return
            self.busy = True
            try:
                self._record(self.one())
            finally:
                self.busy = False

    def one(self) -> dict:
        """A measurement's row (never raises: what went wrong is its `why`)."""
        row: dict = {"at": time.time(), "ok": False, "why": None, "e_deg": None, "rms_deg": None, "rms_px": None, "corners": 0, "trusted": False}
        try:
            if not isinstance(CalStore(Path(self.store_path)).read().get("board", {}).get("model"), dict):
                return {**row, "why": "no board model in the calibration store (the vision baseline is not installed)"}
            st = acquire(self.live)
            if "q" not in st:
                return {**row, "corners": st["corners"], "why": "the plate moved: no still" if st["seen"] else "board not detected"}
            if self._worker is None:
                self._worker = Worker("host.visionwork:VisionWork", self._rig)
            v = self._worker.call("judge", self.store_path, st).result()
        except Exception as e:  # noqa: BLE001 (camd down, the judge failed: a row that says so; the thread lives)
            return {**row, "why": f"{type(e).__name__}: {e}"}
        e_deg = [round(float(x), 4) for x in v["e_deg"]]
        return {**row, "ok": True, "e_deg": e_deg, "rms_deg": round(float(np.sqrt(np.mean(np.square(e_deg)))), 4),
                "rms_px": round(float(v["rms_px"]), 3), "corners": int(v["corners"]), "trusted": float(v["rms_px"]) <= TRUST_PX}

    def _record(self, row: dict) -> None:
        self.rows.append(row)
        try:
            self.log.parent.mkdir(parents=True, exist_ok=True)
            with self.log.open("a") as fh:
                fh.write(json.dumps(row) + "\n")
        except OSError:
            pass  # (the log is a copy: the page's rows stand)


def verb(live, msg: dict) -> dict:
    """cal.vision {since?} (the rows after `since`), cal.vision.live {on}, cal.vision.measure: each answers with the snapshot."""
    vc = getattr(live, "vision", None)
    if vc is None:
        raise ValueError("cal.vision: this machine has no vision calibration (no camera)")
    action = msg.get("action")
    if action == "vision.live":
        vc.set_live(bool(msg["on"]))
    elif action == "vision.measure":
        vc.measure()
    since = msg.get("since")
    return vc.snapshot(None if since is None else float(since))
