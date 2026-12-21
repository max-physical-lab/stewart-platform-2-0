"""The IMU tilt watch on the platform hub: host/rules/zeroswatch.py judges the REAL plate. It is the only IMU detector on the hub (one, so their
statuses cannot disagree). Its blind spot (a whole-tooth slip on three alternating legs leaves the tilt at 0.00°) is #1030; the camera's SlipGuard
stays the net for it.

Every POLL_S (POWERED_POLL_S while the motor supply is on, CONFIRM_S while it holds over the threshold) the thread takes one still window of the plate IMU's raw reads (imuwindow.SECS) when the
plate is idle (restwindow.due): a stream a recording keeps open is listened to (#1065), else the share's hold is taken for the window (imuwindow: espaux.window_hold at IMU_HZ) and given back after.
It judges the window as one look on the 200 Hz grid (zeroswatch.look_residual, the crank held at the window's pose, which is still), and steps the
watch. CONFIRM_HOLDS looks in a row over THRESHOLD_DEG are a doubt: zerocheck.owe blocks motion and holds the powered plate while recording the doubt.
The watch cannot write encoder offsets or establish zero trust. Gravity-based tilt is judged only at rest.
"""

from __future__ import annotations

import json
import logging
import math
import os
import threading
import time
from collections.abc import Callable
from pathlib import Path
from typing import Any

import numpy as np

from core import paths
from host import jsonlog
from host.base.refused import Refused
from host.base.stopthread import join as join_thread
from host.cal import imucal
from host.calrun import consistency, imuturn, imuwindow, restwindow, zerocheck
from host.calrun.calreads import store
from host.rules import zeros, zeroswatch
from host.sense import imumount as IM

POLL_S = (
    consistency.FRESH_S - imuwindow.SECS
)  # s between looks (~29): an agreeing look and its window keep the verdict fresh (~3 % of the ESP's time)
CONFIRM_S = 10.0  # s to the next look while the watch holds over the threshold: CONFIRM_HOLDS looks come in about 30 s
# Powered, the drives hold the plate and a leg can creep under load (fault-holds-power keeps the supply on): the doubt must come within
# consistency.FRESH_S (the rest creep bound, #1120) of the residual crossing THRESHOLD_DEG: one poll, CONFIRM_HOLDS - 1 confirmations, each look SECS
# long. ~7 s: one look is ~14 % of the ESP's time while powered. Unpowered nothing holds the plate against a drive; the admission's fresh verdict
# (host/calrun/consistency.py) asks for a look before anything drives.
POWERED_POLL_S = (
    consistency.FRESH_S - (zeroswatch.CONFIRM_HOLDS - 1) * CONFIRM_S - zeroswatch.CONFIRM_HOLDS * imuwindow.SECS
)
LOG = "tiltwatch.jsonl"
STALE, SKIPPED = "stale", "skipped"  # the watch's own statuses besides zeroswatch's (ok, suspect, doubt, unclosed)
REMEASURE = (
    "jobdesk run --why \"IMU level\" -- sh -c 'SP2_STATE_DIR=~/sp2-state uv run python -m host.analysis.imurec level --hub real'"
    "  # moves the platform (~1 min of stills); jobdesk places it on felix, where the store is"
)  # until then a stale calibration judges nothing


def samples(machine: Any, between: Callable[[], None] | None = None) -> tuple[np.ndarray, np.ndarray]:
    """One still window of the plate IMU's raw reads: stamps (s, unwrapped across the ESP's wrap) and specific force (n, 3) g in the sensor's axes.
    The reads are imuwindow.read_texts': a stream a recording keeps open is listened to and left as it is, else the share's hold is taken and given back after;
    `between` is called after each (restwindow.still_read: a move and back inside the window is seen, #541). ValueError when too few samples came back
    (the ESP's IMU is not there, or the link lost them; a stream that ended inside the window), Refused when the stream running is not in IM.RANGE."""
    texts, _ = imuwindow.read_texts(machine, between)
    got = [p for p in (IM.parse(t, IM.RANGE) for t in texts) if p is not None]
    if len(got) < imuwindow.MIN_SAMPLES:
        raise ValueError(
            f"tilt watch: {len(got)} IMU samples in {imuwindow.SECS:g} s (≥ {imuwindow.MIN_SAMPLES} wanted)"
        )
    t = np.unwrap(np.array([p[3] for p in got], float), period=imuturn.STAMP_WRAP)
    f = np.array([p[0] for p in got], float)
    t, first = np.unique(t, return_index=True)  # strictly increasing for the look: a repeated stamp is one sample
    return t, f[first]


def window(s: Any, st: Any) -> tuple[np.ndarray, np.ndarray, np.ndarray] | str:
    """One still window of raw reads: (stamps, specific force, the crank's pose after it), or why none was to be had (restwindow.still_read)."""
    got = restwindow.still_read(s, st, lambda between: samples(s.machine, between))
    if isinstance(got, str):
        return got
    (t, f), q1 = got
    return t, f, q1


def look(s: Any, t: np.ndarray, f: np.ndarray, q: np.ndarray) -> tuple[float, np.ndarray | None]:
    """The look's residual (deg; inf: no pose closes) and its direction (zeroswatch.look_residual) for one still window, with the IMU's stored calibration. The crank is held at its pose for every
    sample (a still plate has no motion to subtract). `fresh` is True: the caller has checked the calibration against the zeros (imucal.stale). On the
    CAD legs (`host.cad`), as the IMU's fit and THRESHOLD_DEG were measured: the identified ones move a healthy rest from 0.22 to 0.76 deg (#992, #941)."""
    cal = imucal.of(store(s).read())
    return zeroswatch.look_residual(cal, s.host.cad, t, np.tile(q, (len(t), 1)), f, fresh=True)


class TiltWatch:
    """The companion: the watch's state, its last look, its log and its thread (start/stop/ended). `doubts` counts the
    doubts this hub raised; the `tilt_doubt` log line per doubt is the field count (doubts per hour)."""

    def __init__(self, live: Any, log_dir: Path | None = None, *, begin_stream=None) -> None:
        self.live = live
        self.log = (log_dir or paths.board_dir()) / LOG
        self.on = True
        self.watch = zeroswatch.Watch()
        self.status = "ok"
        self.last: dict[str, Any] | None = None
        self.doubts = 0
        self.error: str | None = None
        self._stop = threading.Event()
        self._wake = threading.Event()  # set: look now (look_now), or the stop
        self._cal_stamp: tuple[int, int, int, int] | None = (
            None  # the cal file's (ino, ctime_ns, mtime_ns, size) the cached verdict below was read at
        )
        self._cal_is_stale: bool | None = None
        self._thread = threading.Thread(target=self._run, name="real-tilt", daemon=True)
        self._motion = None
        if os.environ.get("SP2_IMU_MOTION_SHADOW") == "1":
            from host.calrun.motionprobe import (
                MotionProbe,
            )  # lazy: SciPy interpolation is used only by the opt-in probe

            self._motion = MotionProbe(live, begin_stream=begin_stream)

    def start(self) -> None:
        self._thread.start()
        if self._motion is not None:
            self._motion.start()

    def stop(self) -> bool:
        """True when the thread has ended."""
        self._stop.set()
        self._wake.set()
        motion_done = self._motion is None or self._motion.stop()
        return join_thread(self._thread, "tilt watch") and motion_done

    def ended(self) -> bool:
        return not self._thread.is_alive() and (self._motion is None or self._motion.ended())

    def set(self, on: bool) -> None:
        self.on = bool(on)
        if self._motion is not None:
            self._motion.set(self.on)
        if not self.on:
            self.watch, self.status = zeroswatch.Watch(), "ok"

    def _is_stale(self, s: Any) -> bool:
        """Whether the stored IMU calibration no longer stands (`imucal.stale` over the session's store history), cached on the
        cal file's stamp (its inode, ctime, mtime and size: (mtime, size) alone would serve the cached verdict over a same-size
        rewrite inside the mtime granularity, or over a replaced file): a newly stored section moves the file (its rev), so it is
        picked up here without a hub restart, and an unchanged file costs one stat per look or snapshot."""
        st = store(s)
        try:
            f = Path(st.path).stat()
            stamp = (f.st_ino, f.st_ctime_ns, f.st_mtime_ns, f.st_size)
        except (AttributeError, OSError):  # (a store with no file to stamp: read the verdict fresh)
            stamp = None
        if stamp is not None and stamp == self._cal_stamp and self._cal_is_stale is not None:
            return self._cal_is_stale
        stale = imucal.stale(st.history())
        self._cal_stamp, self._cal_is_stale = stamp, stale
        return stale

    def snapshot(self) -> dict:
        status = self.status
        if status == STALE and (s := self.live.session) is not None and not self._is_stale(s):
            status = (
                zeroswatch.OK
            )  # (a calibration stored since the last look (`imurec level`): no longer stale, judged at the next look)
        out = {
            "on": self.on,
            "status": status,
            "streak": self.watch.streak,
            "error": self.error,
            "last": self.last,
        }
        todo = {zeroswatch.DOUBT: zeros.REMEDIES[zeros.DOUBT][1], STALE: REMEASURE}.get(status)
        return {**out, "next": todo} if todo else out

    def cadence(self) -> float:
        """s to the next look."""
        if self.status == zeroswatch.SUSPECT:
            return CONFIRM_S
        s = self.live.session
        try:
            powered = s is not None and s.machine.motor_supply() == "on"
        except Exception:  # noqa: BLE001 the cadence never ends the watch's thread: a supply that cannot be read is looked at as powered
            powered = True
        return POWERED_POLL_S if powered else POLL_S

    def look_now(self) -> None:
        """Ask for a look at once, not at the next poll (host/calrun/consistency.py kick: a stale verdict at admission); its window takes SECS. A
        look running takes it after; an ask while the watch is off takes none."""
        self._wake.set()

    def _run(self) -> None:
        while True:
            self._wake.wait(self.cadence())
            self._wake.clear()
            if self._stop.is_set():
                return
            if not self.on:
                continue
            try:
                self.sample()
                self.error = None
            except Exception as e:  # noqa: BLE001 a failed look is reported; the watch lives
                self.error = f"{type(e).__name__}: {e}"

    def sample(self) -> str:
        """One look, or the reason none was taken. Returns the look's status (zeroswatch's), `stale`, or `skipped` (`last` says why)."""
        s = self.live.session
        if s is None:
            return self._skip("no session")
        st = s.machine.status()
        if (why := restwindow.due(self.live, st)) is not None:
            return self._skip(why)
        if self._is_stale(s):  # the zeros changed since the IMU was measured: the change would read as tilt
            self.status = STALE
            return self._skip(STALE)
        try:
            got = window(s, st)
        except (
            Refused
        ) as e:  # (a stream in other ranges, a stream's tail: a reason no look was taken, counted with the others)
            return self._skip(str(e))
        if isinstance(got, str):
            return self._skip(got)
        t, f, q = got
        try:
            res, turn = look(s, t, f, q)
        except ValueError as e:  # (no lever arm stored, or too few samples: no judgement this look)
            return self._skip(str(e))
        self.watch, status = zeroswatch.step(self.watch, res)
        self.status = status
        self.live.consistency.look(consistency.IMU, status == zeroswatch.OK)
        self.last = {
            "at": time.time(),
            "residual_deg": None if math.isinf(res) else round(res, 4),
            "status": status,
            "streak": self.watch.streak,
        }
        # the residual's direction (deg about the plate's x, y) and whether the drives held the plate (the firmware's state, each drive's, the motor supply): what
        # decomposes a residual afterwards (#1085: a park look's 1.35° could not be told from a lean without them)
        turn_row = None if turn is None else [round(float(x), 4) for x in turn]
        self._log(
            {
                **self.last,
                "turn_deg": turn_row,
                "state": st.state,
                "drives": list(st.drives),
                "supply": s.machine.motor_supply(),
                "q": q.tolist(),
            }
        )
        if status == zeroswatch.DOUBT and zeros.trust_of(s.machine) is not zeros.ZeroTrust.UNCONFIRMED:
            self._doubt(s, res)
        return status

    def _skip(self, why: str) -> str:
        self.last = {"at": time.time(), "skipped": why}
        return SKIPPED

    def _log(self, row: dict) -> None:
        """The look logged whole (`tiltwatch.jsonl`)."""
        self.log.parent.mkdir(parents=True, exist_ok=True)
        with self.log.open("a") as fh:
            fh.write(json.dumps(row) + "\n")

    def _doubt(self, s: Any, res: float) -> None:
        why = (
            f"tilt watch: the plate IMU's tilt is {res:.2f}° off the encoders' FK in {zeroswatch.CONFIRM_HOLDS} looks in a row over "
            f"{zeroswatch.THRESHOLD_DEG:g}°; holding until camera calibration"
        )
        self.doubts += 1
        jsonlog.event(logging.getLogger(__name__), logging.WARNING, "tilt_doubt", why)
        zerocheck.owe(s, why, self.live.hold if s.machine.motor_supply() == "on" else None)


def verb(live: Any, msg: dict) -> dict:
    """calrun.tilt.watch{on}: arm (or disarm) the tilt watch; the answer is its snapshot."""
    w = live.tilt
    if w is None:
        raise ValueError("calrun.tilt.watch: this machine has no ESP IMU watcher")
    w.set(bool(msg["on"]))
    return w.snapshot()
