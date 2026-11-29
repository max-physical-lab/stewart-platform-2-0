"""calrun.record (13 §A10, §B; 06 P3.5c): one bring-up step recorded through the hub, into the calibration's `runs/` folder, in the
form ident's analysers read (ident/step_*.py RECIPE). The analysis is not here: `calrun.step.run` reads what this wrote.

RECORDABLE is the table: each step, its stage (13 §A10: a = the platform's first recordings, b = the excite through the script path,
c = the camera, d = the trial), the files it leaves, and the recorder that makes them (None: not recordable yet, with the reason).
Every recorder refuses before it moves anything (ValueError naming what is missing); a refusal changes no calibration rev.

The recorders read the platform's session (`live.session`) and call its operator methods; the modules they need (ident's analysers,
the tape) load when a step is asked for, so the real machine's process imports this module without them.
"""

from __future__ import annotations

import math
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from . import paths

RUNS = "runs"  # the folder under the calibration file's directory (ident/ctx.py Ctx.runs)
CAN_ADDRESSES = tuple(range(1, 7))  # the six drives' CAN ids (ident/step_can.py record_can)
H5_REPEATS = 10  # ident/step_can.py H5_REPEATS
REST_S = 1.0  # s the plate must hold still before a landing is read
REST_DEG = 0.05  # deg: a still machine's encoders repeat within this (ident/step_can.py Q_STILL)
AT_HOME_DEG = 0.5  # deg: a pose this close to home (every leg) starts a round


@dataclass(frozen=True)
class Step:
    stage: str  # a | b | c | d (13 §A10)
    out: tuple[str, ...]  # the files under runs/ (<s>, <k>, <b> are the step's own parameters)
    recorder: str | None  # a key of RECORDERS; None: not recordable yet
    why: str = ""  # why not, when recorder is None
    camera: bool = False  # the marker camera's pixels are part of it (camd tap, P3.2)


RECORDABLE: dict[str, Step] = {
    "can": Step("a", ("can.json",), "can"),
    "h5": Step("a", ("h5.json",), "h5"),
    "homing": Step("a", ("homing.json",), None, "the marker target is the ChArUco board (X32; ident/marker.py MARKS = vision/target.py's corners), but a hub recording carries no camera frames yet (host/realrecord.py: no camera) and the hub has no hold script for these poses (only excite)", camera=True),
    "servo": Step("b", ("servo_dry_<s>.npz", "servo.npz"), "servo"),  # tap.npz is a person's hammer tap, not a recording
    "latency": Step("b", ("latency.npz", "latency_2.npz", "latency_3.npz"), None, "the marker target is the ChArUco board (X32; ident/marker.py MARKS = vision/target.py's corners), but a hub recording carries no camera frames yet (host/realrecord.py: no camera) and the hub has no hold script for these poses (only excite)", camera=True),
    "legmap": Step("c", ("legmap.npz",), None, "the marker target is the ChArUco board (X32; ident/marker.py MARKS = vision/target.py's corners), but a hub recording carries no camera frames yet (host/realrecord.py: no camera) and the hub has no hold script for these poses (only excite)", camera=True),
    "camera": Step("c", ("camera_holds.npz", "camera_still.npz"), None, "the marker target is the ChArUco board (X32; ident/marker.py MARKS = vision/target.py's corners), but a hub recording carries no camera frames yet (host/realrecord.py: no camera) and the hub has no hold script for these poses (only excite)", camera=True),
    "level": Step("d", ("hold_level_<k>.npz",), "level", camera=True),  # a balance trial with the ball placed by hand (realmodes.start)
    "level-final": Step("d", ("hold_final_<k>.npz",), "level", camera=True),
    "ball": Step("d", ("ball_<b>.npz",), None, "the ball drops are a person's, with the camd tap: not recorded by the hub yet"),
    "rally": Step("d", ("rally.json",), None, "rally is a trial of its own (P5.7): not on the real machine yet"),
    "validate": Step("d", ("script_*.npz", "balance_*.npz", "tap2.npz"), None, "its scripts and the second tap are not on the hub yet"),
}


def runs_dir() -> Path:
    """<calibration dir>/runs: where ident's analysers look (ident/ctx.py)."""
    return paths.calibration_path().parent / RUNS


def refusals(live, step: str, msg: dict) -> list[str]:
    """What stops `step` from being recorded now, one line each (empty: it may start)."""
    out = []
    spec = RECORDABLE[step]
    if getattr(live, "session", None) is None:
        out.append("rig: no platform session (the crank-level rig's calibration is calrun.board.record)")
    if spec.recorder is None:
        out.append(f"not recordable yet: {spec.why}")
    if msg.get("collect") is True and spec.recorder != "servo":
        out.append("collect: only servo's recordings are collected (the others are written as they are made)")
    return out


def start(live, page, msg: dict) -> dict:
    """calrun.record{step, ...}: refused (ValueError, the reasons) or started; the result names the files it writes."""
    step = msg.get("step")
    if not isinstance(step, str) or step not in RECORDABLE:
        raise ValueError(f"calrun.record: step {step!r}: one of {tuple(RECORDABLE)}")
    if why := refusals(live, step, msg):
        raise ValueError(f"calrun.record {step}: " + "; ".join(why))
    recorder = RECORDABLE[step].recorder
    assert recorder is not None  # (refusals: a step with no recorder is "not recordable yet")
    return RECORDERS[recorder](live, page, msg)


def _session(live):
    return live.session


def _write(name: str, doc: dict) -> Path:
    import json  # noqa: PLC0415

    d = runs_dir()
    d.mkdir(parents=True, exist_ok=True)
    p = d / name
    p.write_text(json.dumps(doc))
    return p


def can(live, page, msg: dict) -> dict:
    """The CAN poll (ident/step_can.py poll_can, the hub's machine): six reads over half a second. TEC and REC are not read off the G474
    yet (None: analyse_can says so, a warning)."""
    from ident.step_can import poll_can  # noqa: PLC0415 — the analyser's own poll: the same evidence

    s = _session(live)
    doc = poll_can(s.machine, s.clock.sleep, tec=None, rec=None, addresses=list(CAN_ADDRESSES), firmware=None)
    return {"file": str(_write("can.json", doc))}


def _at_home(s) -> bool:
    """Every pose coordinate within AT_HOME_DEG (mm and deg) of the twin's home (the platform's rest pose, host/realtwin.py)."""
    home = s.ready()[0].home
    with s.runner.lock:
        pose = s.host.measured().copy()
    return bool((abs(pose - home) <= AT_HOME_DEG).all())


def _rest(s, timeout: float = 20.0) -> None:
    """Until the plate has been still for REST_S (within REST_DEG) — an enable is refused while it moves, so this is the landing's wait."""
    end, still, last = s.clock.now() + timeout, 0.0, None
    while s.clock.now() < end:
        q = s.status().q
        if last is not None and abs(q - last).max() <= math.radians(REST_DEG):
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
    it rests. Each call is one repeat and appends to runs/h5.json; the analyser reads the file once H5_REPEATS are in (ident/step_can.py)."""
    import numpy as np  # noqa: PLC0415

    s = _session(live)
    if s.status().state not in ("on", "off"):
        raise ValueError(f"h5: the machine is {s.status().state}: it must be on or off")
    if s.host.lost:
        raise ValueError(f"h5: not while the pose is unknown: {s.host.lost}")
    if s.status().state == "off":
        s.power("enable")
        if not s.wait("on", 10.0):
            raise ValueError("h5: the drives did not come on in 10 s")
    if not _at_home(s):
        raise ValueError("h5: the plate is not at home: put it on home first (a way home is not on the hub yet)")
    home = np.degrees(s.status().q)
    s.power("release")  # (refused by the platform's guard if it is tilted: nothing is let go)
    if not s.wait(("off", "fault"), 10.0):
        raise ValueError("h5: the drives did not release in 10 s")
    _rest(s)
    landed = np.degrees(s.status().q)
    p = runs_dir() / "h5.json"
    doc = {"home_deg": [], "landing_deg": [], "creep_deg_per_h": None}
    if p.exists():
        import json  # noqa: PLC0415

        doc |= json.loads(p.read_text())
    doc["home_deg"].append(home.tolist())
    doc["landing_deg"].append(landed.tolist())
    _write("h5.json", doc)
    return {"file": str(p), "repeats": len(doc["landing_deg"]), "of": H5_REPEATS}


def servo(live, page, msg: dict) -> dict:
    """The excite stream of ident/servo.py (scale `scale`, the whole T_END) through the script path, recorded as the tape `servo_dry_<s>`
    (scale < 1) or `servo` (scale 1). With `collect`, the finished tape is written as the Run file the analyser reads (collect below)."""
    from host import realcmd  # noqa: PLC0415 — the script path (the same as a page's `script` with `record`)
    from ident import servo as _servo  # noqa: PLC0415

    scale = float(msg.get("scale", 1.0))
    name = "servo" if scale == 1.0 else f"servo_dry_{scale:g}"
    if msg.get("collect") is True:
        return {"file": str(collect(name, runs_dir() / f"{name}.npz"))}
    realcmd.record(live, page, {"type": "script", "name": "excite", "scale": scale, "secs": _servo.T_END, "taper": 1.0, "record": name})
    return {"record": name, "tape": str(_tape(name))}


def _tape(name: str) -> Path:
    from host import realrecord  # noqa: PLC0415

    return realrecord.tape_path(name)


def collect(name: str, dest: Path) -> Path:
    """A finished recording's tape as the Run file (ident/log.py Run.save) the analyser loads. ValueError: not recorded (or not finished)."""
    from ident.log import Run  # noqa: PLC0415

    t = _tape(name)
    if not t.exists():
        raise ValueError(f"collect {name}: no recording of that name ({t})")
    dest.parent.mkdir(parents=True, exist_ok=True)
    Run.from_tape(str(t)).save(dest)
    return dest


def level(live, page, msg: dict) -> dict:
    """One level hold (ident/step_level.py RECIPE): a balance trial of START + WINDOW + 0.2 s with its record `hold_<tag>_<k>`
    (tag: level | final). The ball is put at the centre and released by hand when the trial starts; the hold's file is written when it
    ends (host/realdrive.py hold -> host/holdtap.py). Only base k=0 (home): a plan base is not on the real machine yet."""
    from host import realmodes  # noqa: PLC0415
    from ident.level import START, WINDOW  # noqa: PLC0415 — numpy only (ident/calibrate.py's HOLD_S is START + WINDOW)

    k = int(msg.get("k", 0))
    if k != 0:
        raise ValueError(f"calrun.record {msg['step']}: base {k}: only home (k 0) is offered on the real machine (a plan base is not yet)")
    tag = "final" if msg["step"] == "level-final" else "level"
    name = f"hold_{tag}_{k}"
    realmodes.start(live, page, {"mode": "balance", "secs": START + WINDOW + 0.2, "record": name})
    return {"record": name, "file": str(runs_dir() / f"{name}.npz")}


RECORDERS: dict[str, Any] = {"can": can, "h5": h5, "servo": servo, "level": level}
