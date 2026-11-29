"""The skip monitor, owned by the served machine (06 P3.7a; replaces ident/skiplanding.py, which read and drove the retired legs daemon).

When the rig lands at pose 0 (off, the cranks at home, nothing running) the monitor takes two stills from camd, judges each in the VisionWork
child (host/visionwork.py) and decides with ident/skiprule.decide: a skip is `apply` only when two trusted stills agree. Everything is logged to
`skiplog.jsonl` and reported in snapshot(). Arming is not persisted: a restart is `on: false, apply: false` (decision D-P3-7).

The write (`apply`) is not wired yet: with `apply` on, a decision of `apply` is logged as `apply_not_wired` and nothing is written, until
calverbs' zero.apply has the skip source (P3.7 remainder). Visual failures never end the session: the thread catches them and reports them.
"""

from __future__ import annotations

import json
import threading
import time
from dataclasses import asdict
from pathlib import Path

import numpy as np

from host import camproxy, paths
from host.worker import Worker
from ident.skiprule import Decision, Judgement, decide
from ident.stills import stills

HOME_TOL = 0.5  # deg: |q| below this on every crank is pose 0 (the same as host/boardrec.py's HOME_TOL)
LEAVE = 2.0  # deg: a crank this far from pose 0 re-arms the check (one check per arrival)
POLL = 0.2  # s: the thread's period while it waits for the rig to land
FRAMES = 8  # frames per still (ident/stills.py keeps a run of at least this many)
FRAME_PERIOD = 0.1  # s: 10 Hz, as the stills need (a still lasts STILL_S)
LOG = "skiplog.jsonl"


def due(state: str, q_cal: np.ndarray, busy: bool, checked: bool) -> tuple[bool, bool]:
    """(due, checked): the rig has arrived at pose 0 and is off and not busy, and this arrival has not been checked yet.
    Pure: the caller keeps `checked` (it resets when a crank leaves pose 0 by LEAVE). Busy = a run or ramp, a non-hold mode, a script
    or a board recording: the legs are not at rest then, whatever the encoders say."""
    q = np.abs(np.asarray(q_cal, float))
    if float(q.max()) >= np.radians(LEAVE):
        checked = False
    if busy or state != "off" or float(q.max()) >= np.radians(HOME_TOL) or checked:
        return False, checked
    return True, True


def _busy(live) -> bool:
    crank = getattr(live, "crank", None)
    eng = getattr(crank, "eng", None)
    return getattr(eng, "ramp", None) is not None or getattr(live.session, "mode", "hold") != "hold"


def _frame() -> dict:
    code, body, _ = camproxy._get("/frame", timeout=2.0)
    if code != 200:
        raise RuntimeError(f"camd /frame: {code}")
    return json.loads(body)


class SkipMonitor:
    def __init__(self, live, rig_path: str, store_path: str | None = None, log_dir: Path | None = None, worker=None):
        self.live = live
        self.store_path = store_path or str(_default_store())
        self.log = (log_dir or paths.board_dir()) / LOG
        self.on, self.apply = False, False
        self.error: str | None = None
        self.last: dict | None = None
        self.pending: Decision | None = None
        self._checked = False
        self._stop = threading.Event()
        self._rig_path, self._worker = rig_path, worker  # the judge child starts at the first still (its build costs seconds)
        self._thread = threading.Thread(target=self._run, name="real-skip", daemon=True)

    def start(self) -> None:
        self._thread.start()

    def stop(self) -> None:
        self._stop.set()
        if self._worker is not None:
            self._worker.close()

    def set(self, on: bool | None = None, apply: bool | None = None) -> None:
        if on is not None:
            self.on = bool(on)
        if apply is not None:
            self.apply = bool(apply)

    def snapshot(self) -> dict:
        return {"on": self.on, "apply": self.apply, "error": self.error, "last": self.last,
                "pending": None if self.pending is None else asdict(self.pending)}

    def _run(self) -> None:
        while not self._stop.is_set():
            try:
                if not self.on:
                    self._stop.wait(POLL)
                    continue
                st = self.live.session.machine.status()
                q_cal = np.asarray(st.q, float) + np.asarray(self.live.session.calib.zero_error, float)
                ok, self._checked = due(st.state, q_cal, _busy(self.live), self._checked)
                if ok:
                    self.check(st.state)
                self.error = None
            except Exception as e:  # noqa: BLE001 (visual and worker failures are reported, never end the session)
                self.error = f"{type(e).__name__}: {e}"
            self._stop.wait(POLL)

    def acquire(self, frames: int = FRAMES) -> dict | None:
        """One still: camd's frames at 10 Hz, each paired (np.interp on the monotonic clock) with the machine's crank angle at that moment.
        -> the still as the worker takes it (q, ids, px, mono), or None when no still of `frames` frames was taken."""
        zero = np.asarray(self.live.session.calib.zero_error, float)
        ts, qs, rows = [], [], []
        for _ in range(frames):
            t0 = time.monotonic()
            ts.append(t0)
            qs.append(np.asarray(self.live.session.machine.status().q, float) + zero)
            f = _frame()
            rows.append({"t": f["mono"], "mono": f["mono"], "ids": f["ids"], "px": f["px"]})
            time.sleep(max(0.0, FRAME_PERIOD - (time.monotonic() - t0)))
        ts, qs = np.asarray(ts), np.vstack(qs)
        for r in rows:
            r["q"] = [float(np.interp(r["mono"], ts, qs[:, i])) for i in range(6)]
        found = stills(rows)
        if not found:
            return None
        s = max(found, key=lambda s: s.frames)
        return {"q": s.q.tolist(), "ids": s.ids.tolist(), "px": s.px.tolist(), "mono": float(s.t[1]), "frames": s.frames}

    def _judge(self, state: str, still: dict | None) -> Judgement | None:
        if still is None:
            return None
        if self._worker is None:
            self._worker = Worker("host.visionwork:VisionWork", self._rig_path)
        v = self._worker.call("judge", self.store_path, still).result()
        return Judgement(state=state, theta=np.degrees(still["q"]).tolist(), e_deg=v["e_deg"], rms_px=v["rms_px"], corners=v["corners"],
                         bad=v["bad"], q_rad=v["q_rad"], mono=v["mono"])

    def check(self, state: str) -> Decision:
        j1 = self._judge(state, self.acquire())
        j2 = self._judge(state, self.acquire())
        d = decide(j1, j2)
        action = d.action
        if d.action == "apply" and self.apply:
            action = "apply_not_wired"  # the zero write waits for calverbs' skip source (see module doc)
        self.pending = None  # set only by a write that is requested and accepted: none is wired yet
        row = {"at": time.time(), "action": action, "reason": d.reason, "legs": list(d.legs),
               "e_deg": None if j1 is None else [round(x, 3) for x in j1.e_deg], "rms_px": None if j1 is None else round(j1.rms_px, 3)}
        self.last = row
        self._append(row)
        return d

    def _append(self, row: dict) -> None:
        self.log.parent.mkdir(parents=True, exist_ok=True)
        with self.log.open("a") as fh:
            fh.write(json.dumps(row) + "\n")


def _default_store() -> Path:
    from host import calib as _calib  # noqa: PLC0415

    return _calib.default_path()
