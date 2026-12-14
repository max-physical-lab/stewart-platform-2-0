"""Vision calibration (user 11-30), owned by the served machine: how far each leg's reading is from where the camera sees the plate.

One measurement is one still from camd (host/camera/visionacquire.py acquire: the plate held still over FRAMES frames, each paired with the machine's
crank angles) judged on the board model the calibration store holds (host/camera/visionwork.py, in its own child: the same judge as the skip
monitor). Its row: per leg e_deg = true − read (deg), their rms, the still's reprojection rms_px, the corners seen, and whether the still is
trusted (rms_px ≤ TRUST_PX). A measurement that cannot be judged is a row too, with `why`: the board is not in view (no corner in any frame),
no encoder reads to pair the frames with, the plate moved (corners, but no still), camd is down, no board model in the store, or the judge failed.

The stream (host/camera/visionstream.py: every detection paired with the crank at its exposure, judged, with its uncertainty) runs from the
hub's start: the slip guard (host/calrun/slipguard.py, #374) reads every row. It asks camd for its full rate only while something needs it
(`full_rate`), else one detection a second (#491). An emulated machine has no camera of its own (the board camera sees the bench's plate): its
stream starts with Live only, and the slip guard does not read it. Live keeps the rows (the page draws them as a timeline,
Follow reads them, the log keeps them); Live off keeps none. Measure (one still, FRAMES frames) and Calibrate (visionzero) stay on this thread.
Off: a measure() asks for one; a calibrate() runs host/camera/visionzero.py's job (two stills, the re-zero, a check) on the same thread. What the
thread is doing now is `progress` ({job, step, k, n}: a still's frame k of n, the judge, the re-zero), the last job's outcome `result`. Rows are kept in memory for the page (ROWS) and appended to visionlog.jsonl (the board's dir) for good. Reading
the camera never drives a motor: the verbs are free (host/contract/verbtable.py cal.vision*).
"""

from __future__ import annotations

import logging
import traceback
import json
import math
import threading
import time
from collections import deque
from pathlib import Path

from host import jsonlog
import numpy as np

from core import paths
from hwc.serve.deployinfo import energized

from host.cal.calstore import CalStore
from host.camera import visionzero
from host.calrun import zerocheck, zerostate
from host.calrun.slipguard import SlipGuard
from host.cal import calib
from host.camera.visionacquire import FRAMES, acquire
from host.link.readhist import machine_feed
from host.camera.visionstream import VisionStream
from host.base.stopthread import join as join_thread
from host.camera.visiontrim import VisionTrim
from host.camera.visionwork import applied_geom, judge_worker
from host.base.worker import Worker
from host.cal.stills import MIN_IDS
from host.cal.visionlimits import LIMIT, TRUST_PX
from host.rules.applied import TAU_NOMINAL, latency_of

ROWS = 20000  # rows kept for the page: Live streams at camd's detection rate (15 Hz: ~22 min); every row is also in the log
LOG = "visionlog.jsonl"
IDLE = 0.2  # s: the thread's wait while nothing is asked
STILL_FRAMES = (FRAMES, 48)  # a still's frames (cal.vision.still): camd's 15 Hz takes 48 in 3.2 s, inside acquire's ACQUIRE_S


class VisionCal:
    def __init__(self, live, rig: dict, store_path: str | None = None, log_dir: Path | None = None, worker=None, emulated: bool = False):
        self.live, self.emulated = live, emulated
        self.issuer: tuple = (None, None)  # (who, client) of the page that asked the last job (set_follow, calibrate)
        self.epoch: int | None = None  # the Stop count the last calibrate was admitted under (visionzero._voided)
        self.store_path = store_path or str(calib.default_path())
        self.log = (log_dir or paths.board_dir()) / LOG
        self.on = False
        self.slip = SlipGuard(live)  # every recorded row judged for a crank slipped past its encoder (#374)
        self.stream: VisionStream | None = None  # Live's rows (set_live)
        self.tau: tuple[float, float] = _stored_tau(self.store_path)  # the camera's offset (s, 1σ): the store's, else nominal and unknown
        self.lag = None  # the last measure_tau's answer (host/camera/visiondelay.py Lag)
        self.tau_error: str | None = None  # a measured τ the store did not take (it is used anyway, until the hub restarts)
        self.busy = False  # a measurement is being taken
        self.progress: dict | None = None  # {job, step, k, n} while the thread works (the page's bar), else None
        self.result: dict | None = None  # the last calibrate job's outcome (host/camera/visionzero.py), {at, ok, msg, …}
        self.check: dict | None = None  # the last zero check's outcome (host/calrun/zerocheck.py run), {at, ok, msg, by, …} (#432)
        self._job = "measure"  # what the next ask runs: measure | calibrate
        self.rows: deque[dict] = deque(maxlen=ROWS)
        self.follow = VisionTrim(live)  # Follow: Live's trusted rows corrected into the legs' zeros as they come (host/camera/visiontrim.py)
        self._asked = threading.Event()
        self._stop = threading.Event()
        self._rig, self._worker, self._own_worker = (
            rig,
            worker,
            worker is None,
        )  # the judge child: one for Measure and Live (injected by realbuild, else its own), started by its first judgement
        self._thread = threading.Thread(target=self._run, name="real-vision", daemon=True)

    def start(self) -> None:
        self._thread.start()
        if not self.emulated:
            self._ensure_stream()  # from the start: the slip guard judges every row while the machine moves (#374; 12-05: 10.6 rows/s, no stall added)

    def full_rate(self) -> bool:
        """Whether camd's full rate is needed now (else it detects once a second, #491): Live keeps the rows or a recording taps them; or, on the
        bench, the drives may hold power (the slip guard judges a machine that moves, #374) or the camera's pose is asked for (a session waiting for
        its legs, or one that has lost the pose: realturn, solve_fk, at most campose.MAX_AGE old, which the idle rate does not give)."""
        if self.on or (self.stream is not None and self.stream.tap is not None):
            return True
        s = self.live.session
        if self.emulated or s is None or self.live.absent:
            return False
        if s.waiting is not None or s.host.lost is not None:
            return True
        st = s.status()
        return energized(st.state, st.drives)

    def _judge(self) -> Worker:
        if self._worker is None:
            self._worker = judge_worker(self._rig)
        return self._worker

    def stop(self) -> bool:
        """True when the thread and its stream have ended and the own judge is closed. False: one still runs (said on stderr): it keeps the
        judge it uses open, so nothing under a running thread is closed. The stream is told to stop whatever the calibration thread does (it
        reads no stream): a stream left running past a stuck job would keep ended() False after that job ends, and the judge never closes."""
        self._stop.set()
        self._asked.set()
        joined = join_thread(self._thread, "vision calibration")
        if not self._end_stream() or not joined:
            return False
        if self._own_worker and self._worker is not None:
            self._worker.close()
        return True

    @property
    def thread(self) -> threading.Thread:
        """The calibration's thread (`_run`)."""
        return self._thread

    def ended(self) -> bool:
        """No thread of this session's vision calibration is running (the thread, the stream's): the judge may close."""
        return not self._thread.is_alive() and (self.stream is None or self.stream.ended())

    def stopping(self) -> bool:
        """Set by stop(): a job checks it before it writes (host/camera/visionzero.py), so a stop that comes mid-job writes nothing more."""
        return self._stop.is_set()

    def _ensure_stream(self) -> None:
        """The stream of the camera's rows (host/camera/visionstream.py: each detection paired with the crank at its exposure), running. It
        runs from the hub's start whatever the page's Live: the slip guard judges every row (#374); Live decides only which rows are kept.
        After stop(), nothing: a stream (re)started then would outlive the session it judges."""
        if self.stopping():
            return
        if self.stream is None:
            reads = machine_feed(lambda: self.live.session)
            self.stream = VisionStream(
                reads=reads,
                store_path=self.store_path,
                on_row=self._streamed,
                tau_s=self.tau[0],
                tau_sd_s=self.tau[1],
                worker=self._judge(),
                geom=lambda: applied_geom(self.live),
                on_pose=self._camera_pose,
                full=self.full_rate,
            )
            self.stream.start()
        elif self.stream.ended():  # (its thread died (round 7 P7): the stream is kept, its thread replaced)
            self.stream.start()

    def _streamed(self, row: dict) -> None:
        """A streamed row: the slip guard reads every one; Live on keeps it (the page's rows, Follow, the log). Off, nothing is kept: the
        stream at the camera's rate is ~394 MB/day of log (12-05: 430 B a row, 10.6 rows/s)."""
        if self.on:
            self.record(row)
        elif self.guard(row):
            self._log(row)  # (the trip's row is kept: Live off keeps no other)

    def guard(self, row: dict) -> bool:
        """The slip guard on a row; True: it tripped (the host held) and Follow is off (it would trim the loose crank back: #374). An emulated
        machine's cranks are not what the camera sees: no row of it is judged."""
        if self.emulated or not self.slip.consume(row):
            return False
        self.follow.set_on(False)
        return True

    def set_live(self, on: bool) -> None:
        """Live: the stream's rows kept (the page's timeline, Follow, the log) until it is off; off, the stream runs on for the slip guard."""
        if on:
            self._ensure_stream()
        else:
            self.follow.set_on(False)  # (Follow corrects from Live's rows: none without it; the stream is not touched, nor made after a stop())
        self.on = bool(on)

    def set_follow(self, on: bool, who: str | None = None, client: str | None = None) -> None:
        """Follow: Live on, and each estimate of its trusted rows trims the legs it sees off (host/camera/visiontrim.py); off: Live stays as it is.
        `who`/`client`: the page that asked (every increment records it)."""
        if on:
            self.set_live(True)
        self.follow.set_on(on, who, client)

    def _camera_pose(self, pose, t_mono: float) -> None:
        """A judged still's plate pose (mm, deg) into the served host's camera pose (host/sense/campose.py), at the link's time of the
        exposure: the FK seed while it is fresh. Nothing without a session (an absent machine has no host to seed)."""
        s = self.live.session
        if s is not None:
            s.host.camera.set(pose, float(s.clock.at_monotonic(t_mono)))

    def measure_tau(self) -> dict:
        """The camera's time offset from the motion Live has streamed (host/camera/visiondelay.py); a measured one is used by the rows judged
        from now on. Refused unless Live is on (its rows and the encoders' history are the estimate's data)."""
        s = self.stream
        if s is None or not self.on:
            raise ValueError("vision.tau: Live is off: turn it on, then move the cranks (an accelerating motion) while it streams")
        lag = s.estimate_tau()
        if lag.ok:
            self.tau = (lag.tau, lag.sd)
            s.set_tau(lag.tau, lag.sd)
            self.tau_error = _store_tau(self.store_path, lag)
        self.lag = lag
        return lag.as_dict()

    def _end_stream(self) -> bool:
        """The stream stopped (and forgotten); False: it still runs, and it stays (its stop is said again by the next call)."""
        if self.stream is None:
            return True
        if not self.stream.stop():
            return False
        self.stream = None
        return True

    def measure(self) -> None:
        """One measurement, taken on the thread (the page reads it with snapshot: busy and progress, then the row)."""
        self._ask("measure")

    def still(self, frames: int = FRAMES) -> dict:
        """One still now, as it is taken (host/camera/visionacquire.py acquire: {q rad, ids, px raw, mono, frames}), not judged: what a
        recorder pairs with its own samples (host/analysis/imurec.py). No still: {why, seen, corners, paired}. Taken on the caller's thread (at most ACQUIRE_S)."""
        if self.busy or self._asked.is_set():
            raise ValueError(f"cal.vision.still: busy ({(self.progress or {}).get('job', 'measuring')}): wait for it")
        if not STILL_FRAMES[0] <= frames <= STILL_FRAMES[1]:
            raise ValueError(f"cal.vision.still: frames {frames}: {STILL_FRAMES[0]}..{STILL_FRAMES[1]}")
        st = acquire(self.live, frames=frames, tau=self.tau[0])
        return st if "q" in st else {**st, "why": no_still(st)}

    def check_zeros(self) -> None:
        """The zeros check (host/calrun/zerocheck.py) on the thread; ValueError while it is busy."""
        self._ask("zerocheck")

    def calibrate(self, who: str | None = None, client: str | None = None, epoch: int | None = None) -> None:
        """The legs the camera sees off re-zeroed to where it sees them (host/camera/visionzero.py), on the thread; ValueError while it is busy.
        `who`/`client`: the page that asked (the write records it). `epoch`: the Stop count the command was admitted under (a Stop since cancels it)."""

        def arm() -> None:  # (before the thread is woken: it reads them the moment it wakes)
            self.issuer, self.epoch = (who, client), epoch

        self._ask("calibrate", arm)

    def _ask(self, job: str, arm=None) -> None:
        """Ask the thread for `job`. `arm` (if given) sets what the job reads, after the busy check and before the thread is woken."""
        if self.busy or self._asked.is_set():
            raise ValueError(f"vision: busy ({(self.progress or {}).get('job', 'measuring')}): wait for it")
        if arm is not None:
            arm()
        self._job = job
        self._asked.set()

    def step(self, step: str, k: int, n: int) -> None:
        self.progress = {**(self.progress or {}), "step": step, "k": k, "n": n}

    def snapshot(self, since: float | None = None) -> dict:
        rows = [r for r in list(self.rows) if since is None or r["at"] > since]
        return {
            "live": self.on,
            "busy": self.busy or self._asked.is_set(),
            "last": self.rows[-1] if self.rows else None,
            "rows": rows,
            "trust_px": TRUST_PX,
            "limit_deg": LIMIT,
            "progress": self.progress,
            "result": self.result,
            "check": self.check,
            "follow": self.follow.snapshot(),
            "slip": self.slip.tripped,
            "tau": {
                "s": self.tau[0],
                "sd_s": None if math.isnan(self.tau[1]) else self.tau[1],
                "lag": None if self.lag is None else self.lag.as_dict(),
                "store_error": self.tau_error,
            },
            "stream": None if (st := self.stream) is None else {"error": st.error or st.reads.error, "counts": dict(st.counts)},
        }

    def _run(self) -> None:
        while not self._stop.is_set():
            if not self._asked.wait(IDLE):
                continue
            self._asked.clear()
            if self._stop.is_set():
                return
            job, self._job = self._job, "measure"
            self.busy, self.progress = True, {"job": job, "step": "", "k": 0, "n": 1}
            try:
                if job == "calibrate":
                    self.result = {"at": time.time(), **visionzero.calibrate(self, self.issuer, self.epoch)}
                    self._checked(zerostate.trust_by_board(self))  # the board calibration is the proof of its zeros (no still after it)
                elif job == "zerocheck":
                    self._checked(zerocheck.run(self))
                else:
                    self.record(self.one())
            except Exception as e:  # noqa: BLE001 a job's bug: said, and the thread lives (it ended here once, and no zero check ran again, #430)
                jsonlog.event(
                    logging.getLogger(__name__),
                    logging.ERROR,
                    "vision_job_failed",
                    f"vision: {job} failed ({type(e).__name__}: {e})",
                    traceback=traceback.format_exc(),
                )
            finally:
                self.busy, self.progress = False, None

    def _checked(self, out: dict) -> None:
        """The zero check's outcome kept (`check`) and said: the zeros' flags tell only whether it passed (#432)."""
        self.check = {"at": time.time(), **out}
        ok = bool(out.get("ok"))
        level = logging.INFO if ok else logging.WARNING
        jsonlog.event(
            logging.getLogger(__name__), level, "zero_check", f"vision: zero check {'passed' if ok else 'not passed'}: {out.get('msg', '')}", by=out.get("by")
        )

    def one(self) -> dict:
        """A measurement's row (never raises: what went wrong is its `why`)."""
        row: dict = {"at": time.time(), "ok": False, "why": None, "e_deg": None, "rms_deg": None, "rms_px": None, "corners": 0, "trusted": False}
        try:
            geom = applied_geom(self.live)
            if geom is None and not isinstance(CalStore(Path(self.store_path)).read().get("board", {}).get("model"), dict):
                return {**row, "why": "no vision model: the session drives no identification and the store has no board model"}
            label = (self.progress or {}).get("step") or "still"
            st = acquire(self.live, on_frame=lambda k: self.step(label, k, FRAMES), tau=self.tau[0])
            if "q" not in st:
                return {**row, "corners": st["corners"], "why": no_still(st)}
            self.step(f"{label}: judging", FRAMES, FRAMES)
            v = self._judge().call("judge", st, geom).result()
        except Exception as e:  # noqa: BLE001 camd down, the judge failed: a row that says so; the thread lives
            return {**row, "why": f"{type(e).__name__}: {e}"}
        e_deg = [round(float(x), 4) for x in v["e_deg"]]
        return {
            **row,
            "ok": True,
            "e_deg": e_deg,
            "read_deg": [round(float(np.degrees(x)), 4) for x in v["q_rad"]],
            "rms_deg": round(float(np.sqrt(np.mean(np.square(e_deg)))), 4),
            "rms_px": round(float(v["rms_px"]), 3),
            "plate": v.get("plate"),
            "corners": int(v["corners"]),
            "trusted": float(v["rms_px"]) <= TRUST_PX,
        }

    def record(self, row: dict) -> None:
        self.rows.append(row)
        self.guard(row)  # (before Follow: a slipped leg is held and Follow turned off, not trimmed after)
        self.follow.consume(row)
        self._log(row)

    def _log(self, row: dict) -> None:
        try:
            self.log.parent.mkdir(parents=True, exist_ok=True)
            with self.log.open("a") as fh:
                fh.write(json.dumps(row) + "\n")
        except OSError:
            pass  # (the log is a copy: the page's rows stand)


def _stored_tau(store_path: str) -> tuple[float, float]:
    """The τ the store holds (its `latency`: measured on this camera and machine, kept across hub restarts: host/rules/applied.py latency_of),
    else the nominal latency with sd NaN (not measured)."""
    try:
        lat = latency_of(CalStore(Path(store_path)).read())
    except (TypeError, ValueError, OSError):
        lat = None
    return (TAU_NOMINAL, math.nan) if lat is None else lat


def _store_tau(store_path: str, lag) -> str | None:
    """A measured τ into the store's `latency` section, the one store of the camera's latency (method "vision"); a latency written before into
    `camera` (tau_s…) goes with it, the rest of `camera` (the camera step's delta, noise, scale) stays. -> None, or why the store refused it."""

    def fn(doc: dict) -> None:
        ball = {k: v for k, v in (doc.get("latency") or {}).items() if k == "ball"}  # (the ball head's own measurement stays)
        doc["latency"] = ball | {
            "tau": float(lag.tau),
            "tau_use": float(lag.tau),
            "sd": float(lag.sd),
            "n": int(lag.n),
            "rms_rad": float(lag.rms_rad),
            "excitation_rad_s": float(lag.excitation),
            "method": "vision",
            "at": time.strftime("%Y-%m-%dT%H:%M:%S"),
        }
        if isinstance(cam := doc.get("camera"), dict):
            for k in ("tau_s", "tau_sd_s", "at", "rows", "rms_rad", "excitation_rad_s"):
                cam.pop(k, None)
            if not cam:
                del doc["camera"]

    try:
        CalStore(Path(store_path)).update("vision:tau", f"τ {lag.tau * 1e3:.1f} ± {lag.sd * 1e3:.1f} ms from {lag.n} rows", fn)
    except Exception as e:  # noqa: BLE001 (a Conflict, a lock: the τ is used, said, and measured again next time)
        return f"{type(e).__name__}: {e}"
    return None


def no_still(st: dict) -> str:
    """Why acquire took no still (host/camera/visionacquire.py acquire's {seen, corners, paired})."""
    if not st["seen"]:
        return "board not detected"
    if not st.get("paired"):
        return f"no encoder reads at the frames' exposures ({st.get('reads', 'the machine sent none')})"
    return "the plate moved: no still"


def verb(live, msg: dict) -> dict:
    """cal.vision {since?} (the rows after `since`), cal.vision.live {on}, cal.vision.measure: each answers with the snapshot;
    cal.vision.still {frames?}: with the still (VisionCal.still)."""
    vc = live.vision
    if vc is None:
        raise ValueError("cal.vision: this machine has no vision calibration (no camera)")
    action = msg.get("action")
    if action == "vision.still":
        return vc.still(int(msg.get("frames", FRAMES)))
    if action == "vision.live":
        vc.set_live(bool(msg["on"]))
    elif action == "vision.measure":
        vc.measure()
    elif action == "vision.tau":
        vc.measure_tau()
    since = msg.get("since")
    return vc.snapshot(None if since is None else float(since))


BOARD_FRESH_S = 2.0  # s: a latest detection older than this does not say the board is in view now


def board_view(live) -> dict:
    """cal.status's `board`: whether the camera sees the board now, read off the vision stream's latest detection (read-only: no lease, no
    camera opened; the stream runs from the hub's start). `in_view` is None when no detection has come, and `why` says so."""
    st = live.vision.stream if live.vision is not None else None
    last = None if st is None else st.sighting
    if last is None:
        return {"in_view": None, "corners": None, "need": MIN_IDS, "age_s": None, "why": "the camera has made no detection (no camera, or not streaming)"}
    age = time.monotonic() - last["mono"]
    return {
        "in_view": last["corners"] >= MIN_IDS and age <= BOARD_FRESH_S,
        "corners": last["corners"],
        "need": MIN_IDS,
        "age_s": round(age, 2),
        "why": None if age <= BOARD_FRESH_S else f"the last detection is {age:.1f} s old",
    }
