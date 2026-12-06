"""The skip monitor, owned by the served machine.

At rest the monitor takes two stills from camd, judges each in the VisionWork child (host/camera/visionwork.py) and decides with ident/skiprule.decide:
a skip is `apply` only when two trusted stills agree on the same whole teeth. At rest means (the old trigger, main 30834c4c): released (off) with
every crank below pose 0 + HOME_TOL (the legs sag there), or held (on/stopped) within HOME_TOL of pose 0 (θ 16). A release anywhere else (θ80
stays up) is not a landing. One check per arrival: again only after the state changed or a crank moved past LEAVE.

Every check is logged to `skiplog.jsonl` and reported in snapshot(). A judge that fails (the FK does not converge, camd is down, the child dies)
is `not_judged`: logged, and the watcher lives: it never ends the session. Arming is not persisted: a restart is off.

With `apply` armed, a decision of `apply` sets `pending`; nothing is written. The write is the page's own act, calrun.zero.apply{source: skip}
(host/calrun/skipapply.py): under the lease, within SKIP_TTL seconds of the stills, only while the legs are still, and never automatic.
"""

from __future__ import annotations

import json
import threading
import time
from dataclasses import asdict, dataclass, field
from pathlib import Path

import numpy as np

from host.camera import camdfeed
from core import paths
from host.cal import calib
from host.link.readhist import machine_feed
from host.rules.rigmap import to_target
from host.base.stopthread import join as join_thread
from host.base.worker import Worker
from host.camera.visionwork import applied_geom
from host.cal.skiprule import SIGMA_SOURCE, SIGMA_STILL, TOL, Decision, Judgement, chance_of_tooth, correction, decide, verdict
from host.cal.stills import stills
from host.base.rigdata import HOME_TOL

LEAVE = 2.0  # deg of θ: a crank this far from its last check's θ re-arms the check
HELD = ("on", "stopped")
POLL = 0.2  # s: the thread's period while it waits for the rig to land
FRAMES = 8  # frames per still (host/cal/stills.py keeps a run of at least this many: at camd's detection rate, 15 Hz, a still lasts ~0.55 s)
ACQUIRE_S = 4.0  # s: the frames must come by then (camd detects at its MAX_FPS while asked, 15 Hz): else no still
POLL_WAIT = 0.05  # s: one /detections call waits this long for a new detection; the crank is sampled between calls
LOG = "skiplog.jsonl"


@dataclass(frozen=True)
class Pending:
    """A skip that two stills agree on, waiting for the page's write (calrun.zero.apply source skip): the legs, each one's whole-tooth
    correction (deg), the crank angles at the second still (rad), when it was judged (monotonic s) and why."""

    legs: tuple[int, ...]
    corrections: dict[int, float]
    q2: list[float]
    at: float
    reason: str
    evidence: dict = field(default_factory=dict)  # how weak the tooth match is: p_chance (2·tol/tooth), σ, tol, the residual, the rms


def due(state: str, theta, busy: bool, last: tuple[str, np.ndarray] | None) -> bool:
    """Check now? (the retired landing checker's due, on θ.) Once per arrival: not again until the state changed or a crank moved more than LEAVE
    since `last` (the state and θ of the last check). Busy: a run or ramp, a non-idle mode, a script, a board record or a fault: the legs are
    not at rest, whatever the encoders say."""
    th = np.asarray(theta, float)
    if last is not None and state == last[0] and np.abs(th - last[1]).max() <= LEAVE:
        return False
    if busy:
        return False
    if state == "off":  # released at pose 0 the legs sag below it; released anywhere else (θ80 stays up) is not a landing
        return bool(th.max() < 16.0 + HOME_TOL)
    return state in HELD and bool(np.abs(th - 16.0).max() < HOME_TOL)


def _busy(live, st) -> bool:
    eng = live.crank  # the crank rig's Engine (None on the platform rig)
    return (eng is not None and eng.ramp_deg is not None) or live.session.mode != "idle" or bool(st.fault)


def acquire(live, frames: int = FRAMES, on_frame=None, tau: float = 0.0) -> dict:
    """One still: the next `frames` detections camd makes from now, each paired with the crank angles at its exposure (arrival − tau) from
        the machine's stamped encoder reads (host/link/readhist.py: the status is fed in as it is polled; a frame with no trusted reads around its
        exposure has no q, and a still cannot run through it).
        -> the still as the worker takes it (q, ids, px, mono, frames), or, when no still of `frames` frames was taken, {seen, corners, paired}:
        whether any frame saw the board, the most corners one saw, and how many frames had the encoders' reads around their exposure (not seen:
        the board is not in view; seen but none paired: no reads to pair; else the plate moved; host/camera/visioncal.py why). on_frame(k): after
    each frame (k of `frames`). The skip monitor's and the vision calibration's (host/camera/visioncal.py)."""
    reads = machine_feed(lambda: live.session)
    since = camdfeed.head()  # the frames from now on: nothing kept from before
    rows = []
    reads.start()
    try:
        end = time.monotonic() + ACQUIRE_S
        while len(rows) < frames and time.monotonic() < end:
            got = camdfeed.detections(since, POLL_WAIT)
            for d in got["dets"][: frames - len(rows)]:
                since = d["seq"]
                rows.append({"t": d["mono"], "mono": d["mono"], "ids": d["ids"], "px": d["px"]})
                if on_frame is not None:  # (the caller's progress: frame k of `frames`)
                    on_frame(len(rows))
        reads.feed_once()  # the last frame's exposure needs the reads after it
    finally:
        reads.stop()
    rows = rows[:frames]
    if len(rows) < frames:  # (the frames did not come in ACQUIRE_S: no still)
        return {"seen": any(len(r["ids"]) for r in rows), "corners": max((len(r["ids"]) for r in rows), default=0), "paired": 0}
    for r in rows:
        q, _ = reads.at([r["mono"] - tau])
        if np.isfinite(q).all():
            r["q"] = q[0].tolist()
    found = stills(rows)
    if not found:
        paired = sum("q" in r for r in rows)
        return {
            "seen": any(len(r["ids"]) for r in rows),
            "corners": max(len(r["ids"]) for r in rows),
            "paired": paired,
            **({} if paired else {"reads": reads.why(rows[-1]["mono"] - tau)}),
        }
    s = max(found, key=lambda s: s.frames)
    return {"q": s.q.tolist(), "ids": s.ids.tolist(), "px": s.px.tolist(), "mono": float(s.t[1]), "frames": s.frames}


class SkipMonitor:
    def __init__(self, live, rig: dict, store_path: str | None = None, log_dir: Path | None = None, worker=None):
        self.live = live
        self.store_path = store_path or str(calib.default_path())
        self.log = (log_dir or paths.board_dir()) / LOG
        self.on, self.apply = False, False
        self.error: str | None = None
        self.last: dict | None = None
        self.pending: Pending | None = None
        self._last: tuple[str, np.ndarray] | None = None
        self._stop = threading.Event()
        self._rig, self._worker, self._own_worker = (
            rig,
            worker,
            worker is None,
        )  # the judge child starts at the first still (its build costs seconds); an injected one is its owner's to close
        self._thread = threading.Thread(target=self._run, name="real-skip", daemon=True)

    def start(self) -> None:
        self._thread.start()

    def stop(self) -> bool:
        """True when the thread has ended and an own judge is closed; False: the thread still runs (said on stderr) and its judge stays open."""
        self._stop.set()
        if not join_thread(self._thread, "skip monitor"):
            return False
        if self._own_worker and self._worker is not None:
            self._worker.close()
        return True

    @property
    def thread(self) -> threading.Thread:
        """The monitor's thread (`_run`)."""
        return self._thread

    @property
    def worker(self):
        return self._worker

    @worker.setter
    def worker(self, value) -> None:
        self._worker = value

    def ended(self) -> bool:
        return not self._thread.is_alive()

    def set(self, on: bool | None = None, apply: bool | None = None) -> None:
        if on is not None:
            self.on = bool(on)
        if apply is not None:
            self.apply = bool(apply)
        if not self.apply:
            self.pending = None

    def snapshot(self) -> dict:
        p = self.pending
        return {
            "on": self.on,
            "apply": self.apply,
            "error": self.error,
            "last": self.last,
            "pending": None if p is None else {**asdict(p), "corrections": {str(k): v for k, v in p.corrections.items()}},
        }

    def _run(self) -> None:
        while not self._stop.is_set():
            try:
                if not self.on:
                    self._stop.wait(POLL)
                    continue
                st = self.live.session.machine.status()
                q_cal = np.asarray(st.q, float) + np.asarray(self.live.session.calib.zero_error, float)
                theta = to_target("crank", np.degrees(q_cal))  # θ: the crank map's inverse
                if due(st.state, theta, _busy(self.live, st), self._last):
                    self._last = (st.state, theta)
                    self.check(st.state)
                self.error = None
            except Exception as e:  # noqa: BLE001 a failed poll is reported; the watcher lives
                self.error = f"{type(e).__name__}: {e}"
            self._stop.wait(POLL)

    def acquire(self, frames: int = FRAMES) -> dict | None:
        vc = self.live.vision  # (the camera's measured offset, host/camera/visioncal.py: the still's reads at the exposure)
        st = acquire(self.live, frames, tau=vc.tau[0] if vc is not None else 0.0)
        return st if "q" in st else None  # (no still: not judged)

    def _judge(self, state: str, still: dict | None) -> Judgement | None:
        if still is None:
            return None
        if self._worker is None:
            self._worker = Worker("host.camera.visionwork:VisionWork", self._rig)
        v = self._worker.call("judge", self.store_path, still, applied_geom(self.live)).result()  # a judge that fails raises here: check() says not_judged
        return Judgement(
            state=state,
            theta=np.degrees(still["q"]).tolist(),
            e_deg=v["e_deg"],
            rms_px=v["rms_px"],
            corners=v["corners"],
            bad=v["bad"],
            q_rad=v["q_rad"],
            mono=v["mono"],
        )

    def check(self, state: str) -> Decision:
        j1 = j2 = None
        try:
            j1 = self._judge(state, self.acquire())
            j2 = self._judge(state, self.acquire())
            d = decide(j1, j2)
        except Exception as e:  # noqa: BLE001 not judged, never a crash: the FK did not converge, camd is down, the child failed
            d, j1, j2 = Decision("not_judged", f"{type(e).__name__}: {e}"), None, None
        pending, action = None, d.action
        if d.action == "apply" and self.apply and j1 is not None and j2 is not None:
            evidence = {
                "p_chance": round(chance_of_tooth(), 3),
                "sigma_deg": SIGMA_STILL,
                "tol_deg": round(TOL, 3),
                "sigma_source": SIGMA_SOURCE,
                "residual_deg": [round(x, 3) for x in j1.e_deg],
                "rms_px": round(j1.rms_px, 3),
            }
            pending = Pending(d.legs, {i: correction(j1.e_deg[i]) for i in d.legs}, list(j2.q_rad), time.monotonic(), d.reason, evidence)
            action = "pending"
        self.pending = pending  # a new check replaces the last one: only the page's write (skipapply) consumes it
        row = {
            "at": time.time(),
            "state": state,
            "action": action,
            "reason": d.reason,
            "legs": list(d.legs),
            "e_deg": None if j1 is None else [round(x, 3) for x in j1.e_deg],
            "rms_px": None if j1 is None else round(j1.rms_px, 3),
            "verdicts": {} if j1 is None else {f"id{i + 1}": verdict(j1.e_deg[i]) for i in j1.bad},
            "evidence": None if pending is None else pending.evidence,
        }
        self.record(row)
        return d

    def record(self, row: dict) -> None:
        self.last = row
        self.log.parent.mkdir(parents=True, exist_ok=True)
        with self.log.open("a") as fh:
            fh.write(json.dumps(row) + "\n")


def verb(live, msg: dict) -> dict:
    """calrun.skip.watch{on, apply?}: arm (or disarm) the monitor on the crank-level rig; the answer is its snapshot. Not persisted: a restart
    is off. `apply` lets a two-stills decision wait as a pending skip for the page's zero.apply (never automatic)."""
    mon = live.skip
    if mon is None:
        raise ValueError("calrun.skip.watch: this machine is not a crank-level rig")
    mon.set(on=bool(msg["on"]), apply=bool(msg.get("apply", False)))
    return mon.snapshot()
