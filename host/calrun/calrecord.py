"""calrun.record: one bring-up step recorded through the hub, into the calibration's `runs/` folder, in the
form ident's analysers read (ident/step_*.py RECIPE). The analysis is not here: `calrun STEP.run` reads what this wrote.

RECORDABLE is the table: each step, its stage (a = the platform's first recordings, b = the excite through the script path,
c = the camera, d = the trial), the files it leaves, and the recorder that makes them (None: not recordable yet, with the reason).
Every recorder refuses before it moves anything (ValueError naming what is missing); a refusal changes no calibration rev.

The recorders read the platform's session (`live.session`) and call its operator methods; the modules they need (ident's analysers,
the tape) load when a step is asked for, so the real machine's process imports this module without them.
"""

from __future__ import annotations

import math
from concurrent.futures import Future
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable, NamedTuple

from host.base.rigdata import HOME_TOL
from host.cal.bringup_steps import H5_REPEATS
from host.calrun import calroutine
from host.calrun.calhoming import homing  # the landing state's capture (its own module: this one is at its line limit)
from host.calrun.canpoll import STILL_DEG, poll_can  # the analyser reads the same poll's evidence (ident/step_can.py)
from host.calrun.runfiles import need_camera, runs_dir, session_of, write_run
from core.rig import rig_of
from host.rules import excite
from host.session.powerverb import energize_locked  # the one energizing helper: the Stop check and the G474 send under R (#228)

CAN_ADDRESSES = tuple(range(1, 7))  # the six drives' CAN ids (ident/step_can.py record_can)
REST_S = 1.0  # s the plate must hold still before a landing is read


@dataclass(frozen=True)
class Step:
    stage: str  # a | b | c | d (the stages of the RECORDABLE table)
    out: tuple[str, ...]  # the files under runs/ (<s>, <k>, <b> are the step's own parameters)
    recorder: str | None  # a key of RECORDERS; None: not recordable yet
    why: str = ""  # why not, when recorder is None
    camera: bool = False  # the marker camera's pixels are part of it (the camd tap)
    collects: bool = False  # it records a tape that `collect` makes the analyser's file (the others write their files as they record)


RECORDABLE: dict[str, Step] = {
    "can": Step("a", ("can.json",), "can"),
    "h5": Step("a", ("h5.json",), "h5"),
    "homing": Step("a", ("homing.json",), "homing", camera=True),  # the landing state: a tap of the host, nothing moves
    "servo": Step("b", ("servo_dry_<s>.npz", "servo.npz"), "servo", collects=True),  # tap.npz is a person's hammer tap, not a recording
    "latency": Step("b", ("latency.npz", "latency_2.npz", "latency_3.npz"), "latency", camera=True, collects=True),
    "legmap": Step("c", ("legmap_probe.npz",), "legmap", camera=True, collects=True),  # the platform rig: one pose move (host/cal/legmap_pose.py)
    "camera": Step("c", ("camera_holds.npz", "camera_still.npz"), "camera", camera=True, collects=True),
    "level": Step("d", ("hold_level_<k>.npz",), "level", camera=True),  # a balance trial with the ball placed by hand (realmodes.start)
    "level-final": Step("d", ("hold_final_<k>.npz",), "level", camera=True),
    "validate": Step("d", ("script_*.npz", "balance_*.npz", "tap2.npz"), None, "its scripts and the second tap are not on the hub yet"),
}


class Hub(NamedTuple):
    """What the served recorders drive on the served machine, passed in by its registry (host/served/realcmd.py): a script with `record`
    (its name, params and the tape it writes), a balance trial (host/served/realmodes.py start), a recording's tape path, and `collect`
    (tape, dest, holds -> the pending reply): calmarks.collect away from the hub's threads (host/served/realrecord.py collect_tape)."""

    script: Callable[[Any, Any, dict], Any]
    mode: Callable[[Any, Any, dict], Any]
    tape_path: Callable[[str], Path]
    collect: Callable[[str, str, bool], Future]


def _hub(hub: Hub | None) -> Hub:
    if hub is None:
        raise ValueError("calrun.record: this recording runs on the served machine, and no served hub is wired here")
    return hub


def refusals(live, step: str, msg: dict) -> list[str]:
    """What stops `step` from being recorded now, one line each (empty: it may start)."""
    out = []
    spec = RECORDABLE[step]
    if live.session is None:
        out.append("rig: no platform session (the crank-level rig's calibration is calrun.board.record)")
    if spec.recorder is None:
        out.append(f"not recordable yet: {spec.why}")
    collecting = msg.get("collect") is True
    if spec.camera and not collecting and live.session is not None and live.session.runner is not None and live.session.runner.sensor is None:
        out.append("no camera on the session: the marker recordings need the marker camera (camera emu-marks on the emulator)")
    if collecting and not spec.collects:
        out.append("collect: this step writes its files as it records: there is no tape to collect")
    return out


def start(live, page, msg: dict, hub: Hub | None = None) -> dict | Future:
    """calrun.record{step, ...}: refused (ValueError, the reasons) or started; the result names the files it writes (a `collect`: the pending
    result). `hub`: the served machine's entries (Hub) the served recorders drive; the recordings that need none run without it."""
    step = msg.get("step")
    if not isinstance(step, str) or step not in RECORDABLE:
        raise ValueError(f"calrun.record: step {step!r}: one of {tuple(RECORDABLE)}")
    if why := refusals(live, step, msg):
        raise ValueError(f"calrun.record {step}: " + "; ".join(why))
    recorder = RECORDABLE[step].recorder
    assert recorder is not None  # (refusals: a step with no recorder is "not recordable yet")
    return RECORDERS[recorder](live, page, msg, hub)


def can(live, page, msg: dict) -> dict:
    """The CAN poll (host/calrun/canpoll.py poll_can, the hub's machine): six reads over half a second, and the buses' error counters
    (TEC, REC) from the G474's latest HEALTH frame, the worst bus of the two (analyse_can gates both at 0)."""

    s = session_of(live)
    doc = poll_can(s.machine, s.clock.sleep, tec=None, rec=None, addresses=list(CAN_ADDRESSES), firmware=None)
    frames = s.machine.health() if s.machine.has_firmware else []
    if frames:
        h = frames[-1][1]
        doc |= {"tec": max(h.tec), "rec": max(h.rec)}
    return {"file": str(write_run("can.json", doc))}


def _at_home(s) -> bool:
    """Every pose coordinate within HOME_TOL (mm and deg) of the twin's home (the platform's rest pose, host/served/realtwin.py)."""
    home = s.ready()[0].home
    with s.runner.lock:
        pose = s.host.measured().copy()
    return bool((abs(pose - home) <= HOME_TOL).all())


def _rest(s, timeout: float = 20.0) -> None:
    """Until the plate has been still for REST_S (within STILL_DEG) — an enable is refused while it moves, so this is the landing's wait."""
    end, still, last = s.clock.now() + timeout, 0.0, None
    while s.clock.now() < end:
        q = s.status().q
        if last is not None and abs(q - last).max() <= math.radians(STILL_DEG):
            still += 0.1
            if still >= REST_S:
                return
        else:
            still = 0.0
        last = q
        s.clock.sleep(0.1)
    raise ValueError("h5: the plate did not come to rest on the blocks in time")


def h5(live, page, msg: dict) -> dict:
    """One repeat of the H5 back-drive test (ident/step_can.py RECIPE_H5): plate at home, drives on, read home, release, read the landing once
    it rests. Each call is one repeat and appends to the run's h5 JSON; the analyser reads the file once H5_REPEATS are in (ident/step_can.py)."""
    import numpy as np

    epoch = live.admitted_epoch()  # (a Stop admitted after this command voids its Enable)
    s = session_of(live)
    if s.status().state not in ("on", "off"):
        raise ValueError(f"h5: the machine is {s.status().state}: it must be on or off")
    if s.host.lost:
        raise ValueError(f"h5: not while the pose is unknown: {s.host.lost}")
    if s.status().state == "off":
        energize_locked(live, "enable", None, epoch)
        if not s.wait("on", 10.0):
            raise ValueError("h5: the drives did not come on in 10 s")
    if not _at_home(s):
        raise ValueError("h5: the plate is not at home: put it on home first (a way home is not on the hub yet)")
    home = np.degrees(s.status().q)
    s.drive_power("release")
    if not s.wait(("off", "fault"), 10.0):
        raise ValueError("h5: the drives did not release in 10 s")
    _rest(s)
    landed = np.degrees(s.status().q)
    p = runs_dir() / "h5.json"
    doc = {"home_deg": [], "landing_deg": [], "creep_deg_per_h": None}
    if p.exists():
        import json

        doc |= json.loads(p.read_text())
    doc["home_deg"].append(home.tolist())
    doc["landing_deg"].append(landed.tolist())
    write_run("h5.json", doc)
    return {"file": str(p), "repeats": len(doc["landing_deg"]), "of": H5_REPEATS}


def servo(live, page, msg: dict, hub: Hub | None) -> dict | Future:
    """The excite multisine (host/routines/generators/excite.py: the stream's first T_MULTI s; its squares are steps no routine's crank limit admits)
    through the one script path as a routine of that `scale` (the dry-run ladder: each scale its own routine), recorded as the tape `servo_dry_<s>` (scale < 1) or `servo`
    (scale 1: refused by the acceleration check, 16,980 deg/s² against 4,943). With `collect`, the finished tape is written as the Run file the analyser reads (collect below)."""

    hub = _hub(hub)
    scale = float(msg.get("scale", 1.0))
    name = "servo" if scale == 1.0 else f"servo_dry_{scale:g}"
    if msg.get("collect") is True:
        return collect(hub, name, runs_dir() / f"{name}.npz")
    calroutine.play(hub, live, page, "servo", "excite", {"secs": excite.T_MULTI, "taper": 1.0, "scale": scale}, name)
    return {"record": name, "tape": str(hub.tape_path(name))}


def collect(hub: Hub, name: str, dest: Path, holds: bool = False) -> Future:
    """A finished recording's tape made the analyser's file `dest` (calmarks.collect: the whole Run; with `holds`, a pose-hold routine's dwells).
    The tape is read off the hub's threads (#872), so the reply is pending. ValueError: not recorded (or not finished)."""
    t = hub.tape_path(name)
    if not t.exists():
        raise ValueError(f"collect {name}: no recording of that name ({t})")
    return hub.collect(str(t), str(dest), holds)


def level(live, page, msg: dict, hub: Hub | None) -> dict:
    """One level hold (ident/step_level.py RECIPE): a balance trial of START + WINDOW + 0.2 s with its record `hold_<tag>_<k>`
    (tag: level | final). The ball (levelhold.BALL: the hub runs with it, any other is refused) is put at the centre and released by hand
    when the trial starts; the hold's file is written when it
    ends (host/served/reallive.py hold -> host/session/holdtap.py). Only base k=0 (home): a plan base is not on the real machine yet."""
    from host.cal.levelhold import BALL, START, WINDOW  # numpy only (calibrate.HOLD_S = START + WINDOW)  # lazy: keeps host.server startup unchanged

    k = int(msg.get("k", 0))
    if k != 0:
        raise ValueError(f"calrun.record {msg['step']}: base {k}: only home (k 0) is offered on the real machine (a plan base is not yet)")
    if live.opening.ball != BALL:  # a ball that rests on a tilt would store that tilt in the zeros, and the hold would look accepted (#896)
        raise ValueError(
            f"calrun.record {msg['step']}: this hub runs with a {live.opening.ball} ball; a level hold needs a {BALL} ball (--ball {BALL}). REAL's level is the plate IMU's: imurec level"
        )
    tag = "final" if msg["step"] == "level-final" else "level"
    name = f"hold_{tag}_{k}"
    _hub(hub).mode(live, page, {"mode": "balance", "secs": START + WINDOW + 0.2, "record": name})
    return {"record": name, "file": str(runs_dir() / f"{name}.npz")}


CAM_DWELL, CAM_MOVE = 2.0, 1.5  # s: the camera stage's dwell at each pose (~240 frames at 120 fps) and the min-jerk move to it
STILL_DWELL = 3.0  # s: the plate held at home for the camera's pixel noise
LAT_SECS = 6.0  # s: a latency excite (ident/latency.py: the multisine's first seconds are the track's own)
LAT_SCALE = 0.5  # its scale when a step does not say: the multisine's crank acceleration at 1 is 16,980 deg/s² (cap 4,943), at 0.5 4,245


def camera(live, page, msg: dict, hub: Hub | None) -> dict | Future:
    """The camera stage: part "holds" (default), the plate taken through the camera poses (host/cal/calibrate.py CAM_POSES, each a
    measured dwell) as a pose-hold recording `camera_holds`; part "still", the plate held at home for STILL_DWELL s as `camera_still`.
    With `collect`, the finished tape is written as the analyser's file (ident/step_camera.py)."""
    import numpy as np

    from host.cal.calibrate import CAM_POSES, HOME  # the camera poses (the same the sim's stage takes)  # lazy: defers numba

    hub = _hub(hub)
    part = msg.get("part", "holds")
    if part not in ("holds", "still"):
        raise ValueError(f"calrun.record camera: part {part!r}: holds or still")
    name = f"camera_{part}"
    if msg.get("collect") is True:
        return collect(hub, name, runs_dir() / f"{name}.npz", holds=part == "holds")
    need_camera(live)
    offsets = (np.asarray(CAM_POSES, float) - HOME).tolist() if part == "holds" else [[0.0] * 6]
    dwell = CAM_DWELL if part == "holds" else STILL_DWELL
    calroutine.play(hub, live, page, "camera-" + part, "waypoints", calroutine.holds(offsets, dwell, CAM_MOVE), name)
    return {"record": name, "tape": str(hub.tape_path(name))}


def latency(live, page, msg: dict, hub: Hub | None) -> dict | Future:
    """One latency excite (the servo stream's first seconds, ident/latency.py's `excite`) recorded as `latency` (k 1) or `latency_<k>`;
    with `collect`, its tape is written as the analyser's Run file."""
    hub = _hub(hub)
    k = int(msg.get("k", 1))
    if k not in (1, 2, 3):
        raise ValueError(f"calrun.record latency: k {k}: 1, 2 or 3 (the repeats the analyser reads)")
    name = "latency" if k == 1 else f"latency_{k}"
    if msg.get("collect") is True:
        return collect(hub, name, runs_dir() / f"{name}.npz")
    need_camera(live)
    calroutine.play(hub, live, page, "latency", "excite", {"secs": LAT_SECS, "taper": 1.0, "scale": float(msg.get("scale", LAT_SCALE))}, name)
    return {"record": name, "tape": str(hub.tape_path(name))}


def legmap(live, page, msg: dict, hub: Hub | None) -> dict | Future:
    """The platform rig's leg mapping (host/cal/legmap_pose.py): the plate at home, then the pinned probe pose, each dwelt on and seen by the
    camera, as the pose-hold recording `legmap_probe`. With `collect`, its tape is written as legmap_probe.npz (ident/step_homing.py)."""
    import numpy as np

    from kin.crank import CrankIK  # numpy and the IK: the real hub's process loads no simulator  # lazy: defers numba
    from host.cal import legmap_pose  # lazy: defers numba/scipy
    from host.cal.calibrate import HOME  # lazy: defers numba

    hub = _hub(hub)
    name = "legmap_probe"
    if msg.get("collect") is True:
        return collect(hub, name, runs_dir() / f"{name}.npz", holds=True)
    need_camera(live)
    ik = CrankIK(rig_of())
    probe = legmap_pose.probe_pose(ik, HOME, legmap_pose.SIGMA_RAD)
    offsets = [[0.0] * 6, (np.asarray(probe, float) - HOME).tolist()]
    calroutine.play(hub, live, page, "legmap", "waypoints", calroutine.holds(offsets, CAM_DWELL, CAM_MOVE), name)
    return {"record": name, "tape": str(hub.tape_path(name))}


def _plain(recorder: Callable[[Any, Any, dict], dict]):
    """A recorder that drives nothing on the served machine: the hub is not passed on to it."""
    return lambda live, page, msg, hub: recorder(live, page, msg)


RECORDERS: dict[str, Callable[[Any, Any, dict, Hub | None], dict | Future]] = {
    "can": _plain(can),
    "h5": _plain(h5),
    "homing": _plain(homing),
    "servo": servo,
    "level": level,
    "camera": camera,
    "latency": latency,
    "legmap": legmap,
}
