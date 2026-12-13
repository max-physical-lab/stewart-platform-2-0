"""The slip sentinel: the plate IMU's gravity against the encoders' reads, at rest, all the time (layer 1 of the slip pipeline; detect only).

A slip leaves the plate where it was and the encoders reading wrong on some legs, so the vertical the FK of the reads gives parts from the
vertical the IMU feels: the tilt residual. At rest it stays under CLEAN_DEG (host/calrun/slipsolve.py: the measured floor of the holds); a 5° slip
of one leg is 2.2° with the plate level (≥1.7°) and falls as the plate tilts, because the tolerance grows with the tilt (`Obs.weight`): 1.4° at 5°,
0.8° at 10°, 0.6° at 15°, 0.4° at 20°. The smallest single-leg slip over CLEAN_DEG is about 2.3° level, 6° at 10° of tilt, 9° at 15°, 12° at 20°
(the task space is ±15°); a whole crank turn (22.5°) shows at every tilt it reaches. A hold counts when it is over CLEAN_DEG; K holds in a row are a `slip` (a blip, one gravity window disturbed, is only
`suspect`). Tilt-blind slips (the plate's yaw and height) are not seen here: the solver's `unexplained` and the camera's checks are theirs.

Each period (POLL_S; CONFIRM_S while a hold is over the floor and not yet K of them) the thread reads one gravity window when nothing else owns the plate or the ESP's stream: a mode (run, script, follow), a
fault, a recording's stream, or crank movement over STILL_DEG across the window. Every sample is logged whole (`slipwatch.jsonl`: reads,
gravity, tilt, status). Armed from the hub's start (`cal slip-watch --no-on` disarms until the next start); detect only, it never gates or drives.
A `slip` is told in `status` and on the control page with the correction (CORRECT). An IMU calibration older than the zeros (`imucal.stale`)
judges nothing: `status` is `stale`, with the way to measure it again (REMEASURE). Naming the legs and the correction are host/calrun/slipsolve.py's."""

from __future__ import annotations

import json
import math
import threading
import time
from pathlib import Path

import numpy as np

from core import paths
from host.base.stopthread import join as join_thread
from host.cal import imucal
from host.calrun import imuturn, slipsolve
from host.calrun.calreads import store
from host.machine import realesp

POLL_S = 30.0  # s between samples (1 s of the IMU stream each: 3 % of the ESP's time; the REAL smoke measures what it costs the CAN)
CONFIRM_S = 10.0  # s to the next sample while `suspect`: a slip is confirmed in about 3 periods of this, not of POLL_S
STILL_DEG = 0.1  # crank deg: the reads may not move more than this across the gravity window
K = 3  # holds over CLEAN_DEG in a row make a slip (slipguard's K)
# s: one gravity window also answers claims made just after it at the same reads. Its own stream still reads as running for STREAM_LIVE_S (no
# second hold can be taken then), and a board lifted off the plate claims again, by other legs, inside that (REAL 12-13: tripped on it).
REUSE_S = 2 * realesp.STREAM_LIVE_S
LOG = "slipwatch.jsonl"
CORRECT = "cal zero --source slip --legs all"  # the IMU names the leg and re-zeros it (host/calrun/slipflow.py); several legs: cal vision-apply
REMEASURE = "uv run python -m host.analysis.imurec level NAME"  # a stale IMU calibration judges nothing until measured again


def judge(tilt: float, streak: int) -> tuple[str, int]:
    """(status, the streak) after a hold of `tilt` deg given `streak` holds over before: ok | suspect | slip | unclosed. `unclosed` (inf: the reads
    close no pose, outside the workspace) says nothing about gravity: it is no hold over the floor, and the streak stays (#543)."""
    if math.isinf(tilt):
        return "unclosed", streak
    streak = streak + 1 if tilt > slipsolve.CLEAN_DEG else 0
    return ("slip" if streak >= K else "suspect" if streak else "ok"), streak


def due(live, st) -> str | None:
    """Why a sample cannot be taken now (None: it can): the plate or the ESP's stream belongs to something else."""
    s = live.session
    if s.mode != "idle" or st.fault:
        return f"busy: {s.mode}" if s.mode != "idle" else f"fault: {st.fault}"
    on = realesp.streaming(s.machine)
    if on is not False:
        return "no ESP" if on is None else "stream"
    return None


def gravity_window(s, st) -> tuple | str:
    """One gravity window at rest at `st`'s reads (`s`: the session): (imu calibration, the calibrated reads after it, gravity), or why none was to be
    had ("stream": the ESP's stream is someone else's; "no ESP"; "moved": a crank moved in the window)."""
    cal = imucal.of(store(s).read())
    q0 = np.asarray(st.q, float) + s.calib.zero_error
    gate = realesp.stream_gate(s.machine)  # (a recording that begins inside this read waits for it: host/served/recimu.py, #541)
    if gate is not None and not gate.acquire(blocking=False):
        return "stream"  # (a recording is turning the stream on right now)
    try:
        if (on := realesp.streaming(s.machine)) is not False:  # (asked again under the gate: one may have begun since)
            return "no ESP" if on is None else "stream"
        qs = [q0]
        f = imuturn.gravity(s.machine, cal, lambda: qs.append(np.asarray(s.machine.status().q, float) + s.calib.zero_error))
    finally:
        if gate is not None:
            gate.release()
    q1 = np.asarray(s.machine.status().q, float) + s.calib.zero_error
    qs.append(q1)
    moved = np.nanmax(np.abs(np.array(qs) - q0), initial=0.0)  # (a leg with no read, one waiting for its whole turn, is not one that moved)
    if np.degrees(moved) > STILL_DEG:  # (every look in the window, not only its ends: a move and back is seen)
        return "moved"
    return cal, q1, f


def rest_tilt(s) -> float | None:
    """deg between the plate IMU's vertical and the FK of the calibrated reads, one window at rest (inf: the reads close no pose); None: no window."""
    held = gravity_window(s, s.machine.status())
    if isinstance(held, str):
        return None
    cal, q1, f = held
    return slipsolve.tilt_rms(s.host.ik, cal, [slipsolve.Obs.of(cal, q1, f)])


class SlipWatch:
    def __init__(self, live, log_dir: Path | None = None):
        self.live = live
        self.log = (log_dir or paths.board_dir()) / LOG
        self.on = True
        self.status, self.streak = "ok", 0
        self.last: dict | None = None
        self.error: str | None = None
        self._window: tuple | None = None  # (monotonic s, hold): the last gravity window taken (_recent)
        self._stop = threading.Event()
        self._thread = threading.Thread(target=self._run, name="real-slip", daemon=True)

    def start(self) -> None:
        self._thread.start()

    def stop(self) -> bool:
        """True when the thread has ended."""
        self._stop.set()
        return join_thread(self._thread, "slip watch")

    def ended(self) -> bool:
        return not self._thread.is_alive()

    def set(self, on: bool) -> None:
        self.on = bool(on)
        if not self.on:
            self.status, self.streak = "ok", 0

    def snapshot(self) -> dict:
        out = {"on": self.on, "status": self.status, "streak": self.streak, "error": self.error, "last": self.last}
        todo = {"slip": CORRECT, "stale": REMEASURE}.get(self.status)
        return {**out, "next": todo} if todo else out

    def period(self) -> float:
        """s to the next sample."""
        return CONFIRM_S if self.status == "suspect" else POLL_S

    def _run(self) -> None:
        while not self._stop.wait(self.period()):
            if not self.on:
                continue
            try:
                self.sample()
                self.error = None
            except Exception as e:  # noqa: BLE001 a failed sample is reported; the watcher lives
                self.error = f"{type(e).__name__}: {e}"

    def _hold(self):
        """One gravity window at rest: (status, imu calibration, the reads after it, gravity), or None when it cannot be taken (`last` says why)."""
        s = self.live.session
        st = s.machine.status()
        if (why := due(self.live, st)) is not None:
            self.last = {"at": time.time(), "skipped": why}
            return None
        if imucal.stale(store(s).history()):  # (zeros changed since it was measured: it would read that change as a slip, #789)
            self.status, self.streak = "stale", 0
            self.last = {"at": time.time(), "skipped": "stale"}
            return None
        held = gravity_window(s, st)
        if isinstance(held, str):
            self.last = {"at": time.time(), "skipped": held}
            return None
        self._window = (time.monotonic(), (st, *held))
        return (st, *held)

    def _recent(self):
        """The last hold, while it still speaks for the plate: no older than REUSE_S, idle and without a fault, and the reads where they were."""
        if self._window is None:
            return None
        at, held = self._window
        s = self.live.session
        st = s.machine.status()
        moved = np.degrees(np.abs(np.asarray(st.q, float) + s.calib.zero_error - held[2])).max()
        if time.monotonic() - at > REUSE_S or s.mode != "idle" or st.fault or not moved <= STILL_DEG:
            return None
        return held

    def claim_tilts(self, e_deg) -> tuple[float, float] | None:
        """The plate IMU against a camera's claim (host/calrun/slipguard.py): one hold now, then the tilt residual (deg) of the reads and of the reads
        plus `e_deg` (the camera's per-leg offsets), inf where the claimed pose does not close. The stream reading as running: the last window while
        it still speaks (_recent). None: no hold to be had (the plate or the ESP's stream is someone else's): the claim stands unjudged. Not a
        sample: the streak and the log are the sentinel's own."""
        held = self._hold()
        if held is None and (self.last or {}).get("skipped") == "stream":
            held = self._recent()
        if held is None:
            return None
        _, cal, q1, f = held
        ik = self.live.session.host.ik
        obs = [slipsolve.Obs.of(cal, q1, f)]
        return slipsolve.tilt_rms(ik, cal, obs), slipsolve.tilt_rms(ik, cal, obs, tuple(range(len(q1))), np.radians(np.asarray(e_deg, float)))

    def sample(self) -> dict | None:
        """One hold: None when it cannot be taken (the row's `skipped` says why, in `last`), else the logged row."""
        s = self.live.session
        held = self._hold()
        if held is None:
            return None
        st, cal, q1, f = held
        obs = slipsolve.Obs.of(cal, q1, f)
        tilt = slipsolve.tilt_rms(s.host.ik, cal, [obs])
        self.status, self.streak = judge(tilt, self.streak)
        row = {
            "at": time.time(),
            "state": st.state,
            "q": q1.tolist(),
            "g": obs.g.tolist(),
            "tilt_deg": None if tilt == float("inf") else round(tilt, 4),
            "status": self.status,
            "streak": self.streak,
            "imu_rev": cal.rev,
        }
        self.last = row
        self.log.parent.mkdir(parents=True, exist_ok=True)
        with self.log.open("a") as fh:
            fh.write(json.dumps(row) + "\n")
        return row


def verb(live, msg: dict) -> dict:
    """calrun.slip.watch{on}: arm (or disarm) the sentinel; the answer is its snapshot."""
    w = live.slip
    if w is None:
        raise ValueError("calrun.slip.watch: this machine has no ESP IMU watcher")
    w.set(bool(msg["on"]))
    return w.snapshot()
