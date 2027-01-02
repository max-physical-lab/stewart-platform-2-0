"""The IMU tilt watch on the platform hub: host/rules/zeroswatch.py judges the REAL plate. It is the only IMU detector on the hub (one, so their
statuses cannot disagree). Its blind spot (a whole-tooth slip on three alternating legs leaves the tilt at 0.00°) is #1030; the camera's SlipGuard
stays the net for it.

Every POLL_S (POWERED_POLL_S while the motor supply is on, CONFIRM_S while it holds over the threshold) the thread takes one still window of the plate IMU's raw reads (SECS) when the
plate is idle (`due`), listening to the stream the daemon keeps on.
It judges the window as one look on the 200 Hz grid (zeroswatch.look_residual, the crank held at the window's pose, which is still), and steps the
watch. CONFIRM_HOLDS looks in a row over THRESHOLD_DEG are a doubt: zerocheck.owe blocks motion and holds the powered plate while recording the doubt.
The watch cannot write encoder offsets or establish zero trust. Gravity-based tilt is judged only at rest.

The still window is one read at rest, taken only when nothing else owns the plate, and refused, not guessed: `due` names the plate's owner,
`still_read` the crank's move. The daemon keeps the ESP's IMU stream on, at IM.RANGE (rtcore/machines/stewart/daemon/imu_range.rs), so `read_texts`
listens, and any number may read at once. It sends one line, and only when this hub never heard the ranges (`imu cfg`'s answer lost, or a restart
taken from a pong): the daemon does not ask again while the stream runs. With no stream, or with one whose ranges are not known to be IM.RANGE (the
counts would be mis-scaled), the window is refused.
"""

from __future__ import annotations

import json
import logging
import math
import threading
import time
from collections.abc import Callable
from pathlib import Path
from typing import Any

import numpy as np

from core import paths
from hwc.ops import jsonlog
from hwc.serve.refused import Refused
from host.base.stopthread import join as join_thread
from host.cal import imucal
from host.calrun import consistency, zerocheck
from host.calrun.calreads import store
from host.machine import espaux
from host.rules import zeros, zeroswatch
from host.sense import imumount as IM
from host.session.basicmodes import at_rest

SECS, MIN_SAMPLES = 1.0, 50  # s of gravity read at rest, samples it needs
WINDOWS = 3  # reads of SECS at most until MIN_SAMPLES (REAL 12-07, the drives on in the probe: one read gave 45; off and stopped: 100/s)
STILL_DEG = 0.1  # crank deg: the reads may not move more than this across the window
POLL_S = consistency.FRESH_S - SECS  # s between looks (~29): an agreeing look and its window keep the verdict fresh
CONFIRM_S = 10.0  # s to the next look while the watch holds over the threshold: CONFIRM_HOLDS looks come in about 30 s
# Powered, the drives hold the plate and a leg can creep under load (fault-holds-power keeps the supply on): the doubt must come within
# consistency.FRESH_S (the rest creep bound, #1120) of the residual crossing THRESHOLD_DEG: one poll, CONFIRM_HOLDS - 1 confirmations, each look SECS
# long: ~7 s. Unpowered nothing holds the plate against a drive; the admission's fresh verdict
# (host/calrun/consistency.py) asks for a look before anything drives.
POWERED_POLL_S = consistency.FRESH_S - (zeroswatch.CONFIRM_HOLDS - 1) * CONFIRM_S - zeroswatch.CONFIRM_HOLDS * SECS
LOG = "tiltwatch.jsonl"
STAMP_WRAP = 100.0  # s: the ESP's sample stamp wraps (host/sense/imumount.py parse)
STALE, SKIPPED = "stale", "skipped"  # the watch's own statuses besides zeroswatch's (ok, suspect, doubt, unclosed)
REMEASURE = (
    "jobdesk run --why \"IMU level\" -- sh -c 'SP2_STATE_DIR=~/sp2-state uv run python -m host.analysis.imurec level --hub real'"
    "  # moves the platform (~1 min of stills); jobdesk places it on felix, where the store is"
)  # until then a stale calibration judges nothing


def due(live: Any, st: Any) -> str | None:
    """Why a read cannot be taken now (None: it can): the plate is driven or faulted, or the ESP sends no samples."""
    s = live.session
    if not at_rest(s):
        return f"busy: {s.mode}"
    if st.fault:
        return f"fault: {st.fault}"
    return None if espaux.flowing(s.machine) else "no IMU samples"


def still_read(s: Any, st: Any, read: Callable[[Callable[[], None]], Any]) -> tuple[Any, np.ndarray] | str:
    """Run `read(between)` inside the stillness check: (what `read` returned, the crank's pose after it), or "moved". `between` is called after each
    read of the stream, so a move and back inside the window is seen (#541); the crank must stay within STILL_DEG over all of it."""
    q0 = np.asarray(st.q, float) + s.calib.zero_error
    qs = [q0]
    out = read(lambda: qs.append(np.asarray(s.machine.status().q, float) + s.calib.zero_error))
    q1 = np.asarray(s.machine.status().q, float) + s.calib.zero_error
    qs.append(q1)
    if (
        np.degrees(np.nanmax(np.abs(np.array(qs) - q0), initial=0.0)) > STILL_DEG
    ):  # (a leg with no read is not one that moved)
        return "moved"
    return out, q1


def read_texts(machine, between: Callable[[], None] | None = None) -> tuple[list[str], list[tuple[int, int]]]:
    """The ESP's lines of one rest window (reads of SECS link s until MIN_SAMPLES, WINDOWS at most) and per read (IMU samples, lines the link lost): which
    one cut REAL's probe read to 45 is in the refusal that follows. `between`: called after each read (the tilt watch looks at the reads there: a move
    and back inside the window is seen, #541). A stream that ends inside the window leaves too few samples: the caller refuses it."""
    if not espaux.flowing(machine):
        raise Refused("imu: the ESP32-C3 sends no samples (the daemon asks for its stream every 2 s): not read")
    if espaux.stream_ranges(machine) is None:
        machine.esp(IM.RANGE.command)
    if (heard := espaux.stream_ranges(machine)) != IM.RANGE:
        said = "no `imu cfg` answer heard" if heard is None else f"heard {heard}"
        raise Refused(
            f"imu: the stream is not known to be in the ranges the reads are scaled for ({IM.RANGE}; {said}): not read"
        )
    texts: list[str] = []
    reads: list[tuple[int, int]] = []
    for _ in range(WINDOWS):
        got = espaux.hear(machine.link, SECS)
        texts += [ln["text"] for ln in got["lines"]]
        reads.append((sum(IM.parse(ln["text"], IM.RANGE) is not None for ln in got["lines"]), got["lost"]))
        if between is not None:
            between()
        if sum(n for n, _ in reads) >= MIN_SAMPLES:
            break
    return texts, reads


def samples(machine: Any, between: Callable[[], None] | None = None) -> tuple[np.ndarray, np.ndarray]:
    """One still window of the plate IMU's raw reads: stamps (s, unwrapped across the ESP's wrap) and specific force (n, 3) g in the sensor's axes.
    The reads are read_texts'; `between` is called after each (still_read: a move and back inside the window is seen, #541).
    ValueError when too few samples came back (the link lost them, or the stream ended inside the window), Refused when none come or they are not in
    IM.RANGE."""
    texts, _ = read_texts(machine, between)
    got = [p for p in (IM.parse(t, IM.RANGE) for t in texts) if p is not None]
    if len(got) < MIN_SAMPLES:
        raise ValueError(f"tilt watch: {len(got)} IMU samples in {SECS:g} s (≥ {MIN_SAMPLES} wanted)")
    t = np.unwrap(np.array([p[3] for p in got], float), period=STAMP_WRAP)
    f = np.array([p[0] for p in got], float)
    t, first = np.unique(t, return_index=True)  # strictly increasing for the look: a repeated stamp is one sample
    return t, f[first]


def window(s: Any, st: Any) -> tuple[np.ndarray, np.ndarray, np.ndarray] | str:
    """One still window of raw reads: (stamps, specific force, the crank's pose after it), or why none was to be had (still_read)."""
    got = still_read(s, st, lambda between: samples(s.machine, between))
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

    def __init__(self, live: Any, log_dir: Path | None = None) -> None:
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

    def start(self) -> None:
        self._thread.start()

    def stop(self) -> bool:
        """True when the thread has ended."""
        self._stop.set()
        self._wake.set()
        return join_thread(self._thread, "tilt watch")

    def ended(self) -> bool:
        return not self._thread.is_alive()

    def set(self, on: bool) -> None:
        self.on = bool(on)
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
        if (why := due(self.live, st)) is not None:
            return self._skip(why)
        if self._is_stale(s):  # the zeros changed since the IMU was measured: the change would read as tilt
            self.status = STALE
            return self._skip(STALE)
        try:
            got = window(s, st)
        except Refused as e:  # (no stream, or one in other ranges: a reason no look was taken, counted with the others)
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
