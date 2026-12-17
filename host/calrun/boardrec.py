"""calrun.board.record: the board calibration's still poses, driven by the hub.

The poses and their segments are host/calrun/boardrun.py's pure functions (design, segment). The preconditions:
crank-level rig; the machine off, on or stopped, with no fault; every leg within REST_TOL of pose 0; camd healthy and on the board profile.
Then camd records the plate (POST /record, mode plate), the drives are enabled if they are off, and the poses run in blocks of PER_RUN, each
block a traj from where the legs stand, through the crank engine (engine.start_run). A run that aborts is sent again (RETRIES); any other end
stops and holds. The legs are released only at pose 0 (HOME_TOL); anywhere else they are stopped and held, and a person decides. camd stops,
and link JSON records the runs and how the record ended. The run is a thread; the verbs see it through `frame.cal` (not yet built).
A Stop admitted after the record was admitted ends it `stopped` before it enables or starts any run (`Record._admitted`). The record's end
(the release at pose 0, or the stop away from it) is not a drive start and is not voided by a Stop: a release is the safe direction, and
a stop only holds."""

from __future__ import annotations

import json
import threading
import time
import urllib.request
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path

import numpy as np

from host.base.rigdata import CRANK
from host.camera import camproxy
from core import durable, paths
from host.cranklevel.rigengine import Engine
from kin.crank import CrankIK
from source import provenance
from host.calrun.boardrun import BOARD_DT, PEAK, PER_RUN, design, segment, thetas
from core.rig import rig_of
from host.base.rigdata import HOME_TOL

GATE = 4.0  # deg: a run's tracking limit (host/calrun/boardrun.py GATE)
RETRIES = 2  # a run that aborts is sent again this many times (write stalls under felix's load)
REST_TOL = 3.0  # deg: each leg this close to pose 0 to start
LIVE_STATES = ("off", "on", "stopped")
RECORD_S = 900.0  # s: camd's cap on the recording (the record stops itself at its end)
PROFILE = "board"


def missing(rig: str, state: str, fault, legs_off_home: float | None, camd: dict, name_taken: bool) -> list[str]:
    """What stops the record from starting, named as the page shows it (an empty list: go). `legs_off_home`: the largest distance of a leg from
    pose 0 (deg), None when unknown."""
    out = []
    if rig != CRANK:
        out.append("rig: crank-level traj")
    if state not in LIVE_STATES:
        out.append(f"state: off, on or stopped (now {state})")
    if fault:
        out.append(f"fault: {fault}")
    if legs_off_home is None:
        out.append("legs: their angles are unknown")
    elif legs_off_home > REST_TOL:
        out.append(f"legs: {legs_off_home:.1f} deg from pose 0 (at most {REST_TOL:g})")
    if camd.get("camera") != "ok":
        out.append(f"camera: {camd.get('camera', 'down')}")
    elif camd.get("profile") != PROFILE:
        out.append(f"camera profile: {camd.get('profile')} (board needed)")
    if name_taken:
        out.append("name: already recorded")
    return out


def plan(scale: float, th_now, ik) -> dict:
    """The poses to run, as blocks of PER_RUN, each block's segments from where the legs stand: {poses, blocks, th} (th: each pose's theta)."""
    P = design(scale)
    th = thetas(ik, P)
    blocks = [th[i : i + PER_RUN] for i in range(0, len(th), PER_RUN)]
    return {"poses": len(P), "blocks": len(blocks), "th": th, "first": segment(th_now, blocks[0]) if blocks else None}


def link_doc(
    runs: list[dict], plan_doc: dict, scale: float, rig_sha: str | None, calib_rev, basis: str, ended: str
) -> dict:
    """link JSON: the runs this record made, the plan, and how it ended (`done`, `stopped`, `aborted`, `away`)."""
    return {
        "runs": runs,
        "plan": {"poses": plan_doc["poses"], "blocks": plan_doc["blocks"]},
        "scale": scale,
        "rig_sha": rig_sha,
        "calib_rev": calib_rev,
        "basis": basis,
        "ended": ended,
        "at": time.strftime("%Y-%m-%dT%H:%M:%S"),
    }


def camd_post(path: str, timeout: float = 5.0) -> dict:
    """camd's POST (the routes of vision/camd_http.py): {ok, msg}; OSError when camd is not answering."""
    req = urllib.request.Request(camproxy.CAMD + path, method="POST")
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return json.loads(r.read())


RECORD_MODES = ("plate", "lens", "video")  # camd's record modes (the check in vision/camd.py record(); the camd verb rows pin these)
PROFILES = ("board", "ball")  # camd's camera profiles (vision/camd.py PROFILES; the camd verb rows pin these)


def camd_control(action: str, **kw) -> dict:
    """One camd control POST (record / stop / profile), the hub's one path to it (#1212: scripts
    used to POST camd directly, beside the hub's lease; reads stay direct — vision/camd_http.py's
    GETs — only control moved). Arguments in the query (camd reads only the query); camd's refusal
    as {ok: False, msg}; OSError when camd is not answering."""
    import urllib.error
    from urllib.parse import urlencode

    args = {k: (int(v) if isinstance(v, float) and v.is_integer() else v) for k, v in kw.items() if v is not None}
    path = f"/{action}" + (f"?{urlencode(args)}" if args else "")
    try:
        return camd_post(path)
    except urllib.error.HTTPError as e:
        try:
            msg = json.loads(e.read()).get("msg")
        except ValueError:
            msg = None
        return {"ok": False, "msg": f"HTTP {e.code}: {msg or e.reason}"}


class _Stopped(Exception):
    """A Stop came after the record was admitted: the record ends `stopped` (Record._admitted)."""


@dataclass
class Record:
    """One board record on a live crank rig: the thread that runs the poses. `start` checks the preconditions and raises ValueError with the
    list (`missing: ...`); `join` waits for the end (tests, and the hub's last word)."""

    name: str
    eng: Engine  # the crank rig's engine (the loop lock is taken around each call)
    lock: threading.RLock  # the crank rig's loop lock
    camd: Callable[[str], object]  # camd_post: (path) -> camd's answer
    th_pose0: np.ndarray  # theta of each leg at pose 0 (from the ik)
    blocks: list
    poses: int
    scale: float
    calib_rev: object
    rig_sha: str | None
    dir: Path
    epoch: int  # the Stop count the record was admitted under: its runs' installs thaw a Stop's freeze only if none came since (Engine.installed)
    ended: str = ""
    runs: list = field(default_factory=list)  # the runs' install records, appended as they run (boardcal reads it)
    _thread: threading.Thread | None = None
    check_stop: Callable[[], None] | None = (
        None  # raises ValueError once a Stop came after the record was admitted (live.check_stop)
    )

    def _admitted(self) -> None:
        """Before anything is enabled or run, under the loop's lock: a Stop admitted since the record was (`check_stop`) ends it, stopped."""
        if self.check_stop is not None:
            try:
                self.check_stop()
            except ValueError as e:
                raise _Stopped(str(e)) from e

    def start(self) -> None:
        self._thread = threading.Thread(target=self.run, name="board-record", daemon=True)
        self._thread.start()

    def join(self, timeout: float = 600.0) -> str:
        if self._thread is not None:
            self._thread.join(timeout)
        return self.ended

    def _wait_run(self, timeout: float) -> str:
        end = time.monotonic() + timeout
        while time.monotonic() < end:
            with self.lock:
                run = self.eng.run
                phase = None if run is None else run.phase
            if phase is None or phase not in ("arming", "running", "pausing", "paused"):
                return "none" if phase is None else phase
            time.sleep(0.05)
        return "timeout"

    def run(self) -> None:
        self.ended = "done"
        try:
            self.camd(
                f"/record?name={self.name}&mode=plate&seconds={RECORD_S:g}"
            )  # (camd stops at the end below: this only caps it)
            with self.lock:
                self._admitted()
                if self.eng.m.status().state == "off":
                    self.eng.begin_enable()
            for block in self.blocks:
                for attempt in range(RETRIES + 1):
                    with self.lock:
                        self._admitted()  # (every run: a Stop that came while the last one ran, or while camd answered, starts none)
                        here = self.eng.th_now()
                        seg = segment(here, block)
                        self.eng.start_run(
                            {"mode": "traj", "traj": seg.tolist(), "dt": BOARD_DT, "peak": PEAK, "gate": GATE},
                            self.epoch,
                        )
                    phase = self._wait_run(600.0)
                    self.runs.append({"phase": phase, "poses": len(block), "attempt": attempt})
                    if phase == "done":
                        break
                    if phase != "aborted":
                        self.ended = "stopped" if phase != "timeout" else "aborted"
                        return
                else:
                    self.ended = "aborted"
                    return
            with self.lock:  # O(1) under R: the release's state, or the stop's (#274, #270)
                here = self.eng.th_now()
                home = float(np.abs(here - self.th_pose0).max()) <= HOME_TOL
                release = self.eng.release_state() if home else None
                if not home:
                    self.eng.stop_after_lock("board record: not at pose 0")
            if release is not None:
                self.eng.run_after_lock(
                    release
                )  # the G474 release and the run's end line, outside R; a refusal raises to the record's error
            else:
                self.ended = "away"
        except _Stopped:  # a Stop came: the Stop itself stopped the machine (its own call); nothing more starts
            self.ended = "stopped"
        except Exception as e:  # noqa: BLE001 the record's own end: the drives are stopped, the reason is in link JSON
            self.ended = f"error: {type(e).__name__}: {e}"
            with self.lock:
                if self.eng.c_deg is not None:
                    self.eng.stop_after_lock("board record failed")
        finally:
            try:
                self.camd("/stop")
            except OSError:
                pass
            self.dir.mkdir(parents=True, exist_ok=True)
            # the record's provenance (rig, calibration rev, how it ended): evidence, written whole through the one writer
            durable.replace_file(
                (self.dir / "link.json"),
                json.dumps(
                    link_doc(
                        self.runs,
                        {"poses": self.poses, "blocks": len(self.blocks)},
                        self.scale,
                        self.rig_sha,
                        self.calib_rev,
                        "operator",
                        self.ended,
                    ),
                    indent=1,
                ).encode(),
            )


def board_dir_of(name: str) -> Path:
    """Where a record's files go: the board directory's own folder for the name (refused when it is taken: `missing`)."""
    return paths.board_dir() / name


def start(live, msg: dict) -> dict:
    """Start a board record: refused with what is missing (missing), one at a time; the record runs on its own thread."""
    if live.crank is None:
        raise ValueError("calrun.board.record: the crank-level rig only (its poses are traj runs of the crank engine)")
    name = str(msg.get("name", ""))
    if not paths.RECORD_NAME.match(name):
        raise ValueError(f"calrun.board.record: name {name!r}: letters, digits, _ - . (at most 64)")
    if live.board is not None and live.board._thread is not None and live.board._thread.is_alive():
        raise ValueError("calrun.board.record: a board record is under way")
    scale = float(msg.get("scale", 0.5))
    rig = rig_of()
    ik = CrankIK(rig)
    poses = design(scale)
    th = thetas(ik, poses)
    eng = live.crank
    with live.crank.lock:
        st = eng.m.status()
        here = eng.th_now()
    off_home = None if not np.isfinite(here).all() else float(np.abs(here - th[0]).max())
    why = missing(CRANK, st.state, st.fault, off_home, camproxy.health(), board_dir_of(name).exists())
    if why:
        raise ValueError("missing: " + "; ".join(why))
    epoch = (
        live.admitted_epoch()
    )  # (the admission: a Stop admitted after this command voids the record before it enables or runs anything)
    rec = Record(
        name=name,
        eng=eng,
        lock=live.crank.lock,
        camd=camd_post,
        th_pose0=th[0],
        blocks=[th[i : i + PER_RUN] for i in range(0, len(th), PER_RUN)],
        poses=len(poses),
        scale=scale,
        calib_rev=live.session.calib.rev,
        rig_sha=provenance.commit(),
        dir=board_dir_of(name),
        check_stop=lambda: live.stops.check(epoch),
        epoch=epoch,
    )
    live.board = rec
    rec.start()
    return {"name": name, "poses": len(poses), "blocks": len(rec.blocks)}
