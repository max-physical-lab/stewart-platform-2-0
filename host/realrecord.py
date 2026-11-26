"""A run of the served machine, recorded: an hwc.run/1 file for the replay page (host/record.py's format, web/replay.html).

`{type: record, script, name, …}` (host/realscripts.py) runs a script and taps the host while it does: ident/log.py's Recorder, the
host's own per-tick record, the same on the real, the emulated and the simulated machine. When the script is over (or a Stop, the page
leaving, … ended it: `meta.ended`) the tap is removed under the tick's lock, and the file is made and written off every safety thread:

- `t` s from the first tick, a sample every tick/`step` (about FPS a second); `q` the machine's joints at the pose the encoders say
  (their reads, trim applied, through the host's FK), `base.pose` that pose; `extra.setpoint` and `extra.setpoint_joints` the host's
  setpoint and its joints (host/record.py setpoint_joints). Joints are solved by the one function the live frames use
  (host/hostframe.py Drawn.target, a pose past the reach keeps the last), then unwrapped in time as the setpoint's are.
- no ball, camera or estimate: the replay page shows the machine and the setpoint ghost (`meta.kind` "script").

`document` takes the Run a Recorder leaves, so the simulated machine's (ident/sim.py stream) is written by the same code."""

from __future__ import annotations

import re
import threading
import time
from pathlib import Path

import numpy as np
from hwc import run as hwcrun

from balance import joints
from ident.log import Recorder
from ident.log import Run

from . import hostframe, robotjson
from .host import ZERO, Host
from .record import FPS, OUT, setpoint_joints

NAME = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.-]{0,63}$")


def stamp_name(machine: str, script: str) -> str:
    return f"real-{machine.replace(':', '-').replace('/', '-')}-{script}-{time.strftime('%m%d-%H%M%S')}"


class Recording:
    """The tap on a host while a script runs (attach and detach under the tick's lock: host/realrun.py)."""

    def __init__(self, name: str, label: str, meta: dict):
        if not NAME.match(name):
            raise ValueError(f"record name {name!r}: letters, digits, _ - . (a file name), at most 64")
        self.name, self.label, self.meta, self.trim = name, label, meta, None
        self._tap, self._host = Recorder(), None

    def attach(self, host) -> None:
        self._host = host
        self._tap.attach(host)

    def detach(self) -> None:
        host = self._host
        assert host is not None
        host.__dict__.pop("tick", None)  # (the tap's wrappers were instance attributes over the class's methods)
        host.__dict__.pop("frame", None)
        self.trim = None if host.trim is None else host.trim.copy()

    def run(self) -> Run:
        return self._tap.run()


def document(rig: dict, plant, run: Run, trim, name: str, label: str, meta: dict) -> dict:
    """The hwc.run/1 document of `run` (ident/log.py Run): see the module's doc."""
    dt = float(np.median(np.diff(run.tick_t)))
    step = max(1, round(1 / FPS / dt))
    idx = np.arange(0, len(run.tick_t), step)
    ref, drawn = Host(rig), hostframe.drawn(plant)
    trim = np.zeros(6) if trim is None else np.asarray(trim, float)
    pose, last = [], ZERO.copy()
    for i in idx:
        q = run.read_q[i] + trim
        last = ref.fk(q) if np.isfinite(q).all() else last  # (a read not there yet: the pose before)
        pose.append(last)
    q6: list = []
    for p in pose:
        q6.append(drawn.target(p) or (q6[-1] if q6 else drawn.target(ZERO)))
    qs = np.unwrap(np.array(q6), axis=0)
    sp = run.setpoint[idx]
    flat = [[x for leg in row for x in leg] for row in joints.rounded(qs)]
    return hwcrun.make(robotjson.robot_of(rig), name=name, label=label, fps=round(1 / (dt * step), 1), scene=robotjson.SCENE,
                       t=np.round(run.tick_t[idx] - run.tick_t[0], 5).tolist(), q=flat,
                       base=[{"pose": np.round(p, 4).tolist()} for p in pose],
                       meta={**meta, "kind": "script", "trim": trim.tolist()},
                       extra={"setpoint": np.round(sp, 4).tolist(),
                              "setpoint_joints": joints.rounded(setpoint_joints(rig, sp))})


def write(doc: dict, rig: dict, out: Path | None = None) -> Path:
    """<out>/<name>.json, checked against the rig's robot document, and the run list (index.json) made again."""
    out = OUT if out is None else out
    path = hwcrun.write(out / f"{doc['name']}.json", doc, robotjson.robot_of(rig))
    hwcrun.write_index(out)
    return path


def save_soon(live, rec: Recording, ended: str) -> None:
    """Make and write the file on a thread of its own (a minute of IK is no work for the watchdog's); told to the pages, or why not."""
    def work() -> None:
        try:
            plant = live.session.ready()[0]
            doc = document(live.rig, plant, rec.run(), rec.trim, rec.name, rec.label, {**rec.meta, "ended": ended})
            path = write(doc, live.rig)
            live._out({"type": "recorded", "name": rec.name, "path": str(path), "samples": len(doc["t"]), "ended": ended})
        except Exception as e:  # noqa: BLE001 — (a recording that cannot be made is told, not the session's end)
            live._out({"type": "error", "message": f"record {rec.name}: {type(e).__name__}: {e}"})
    threading.Thread(target=work, name="real-record", daemon=True).start()
