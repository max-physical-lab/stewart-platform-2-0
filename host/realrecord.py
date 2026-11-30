"""A run of the served machine, recorded: an hwc.run/1 file for the replay page (host/record.py's format, web/replay.html).

`{type: record, script, name, …}` (host/realscripts.py) runs a script and taps the host while it does: ident/log.py's Recorder, the
host's own per-tick record, the same on the real, the emulated and the simulated machine. When the script is over (or a Stop, the page
leaving, … ended it: `meta.ended`) the tap is removed under the tick's lock, and the files are made in the certify worker's process
(`make`: its IK and its writes are no work for the tick's GIL; the tick's process takes only the run's arrays and sends them). The record
is the tape (`<tapes>/<name>.tape.jsonl.gz`, sp2.tape/1, host/tapeout.py write_run; ident/log.py Run.from_tape reads it back); the
replay page's hwc.run/1 document (`<runs>/<name>.json`) is derived from the same Run:

- `t` s from the first tick, a sample every tick/`step` (about FPS a second); `q` the machine's joints at the pose the encoders say
  (their reads, trim applied, through the host's FK), `base.pose` that pose; `extra.setpoint` and `extra.setpoint_joints` the host's
  setpoint and its joints (host/record.py setpoint_joints). Joints are solved by the one function the live frames use
  (host/hostframe.py Drawn.target, a pose past the reach keeps the last), then unwrapped in time as the setpoint's are.
- no ball, camera or estimate: the replay page shows the machine and the setpoint ghost (`meta.kind` "script").

`document` takes the Run a Recorder leaves, so the simulated machine's (ident/sim.py stream) is written by the same code."""

from __future__ import annotations

import hashlib
import re
import time
from pathlib import Path

import numpy as np

from balance import joints
from host import paths, tape
from host.tapeout import SCRIPT_CHANNELS, write_run
from ident.log import Recorder, Run

from .host import ZERO, Host

# The makers of a file (the IK of the pose, the run document) load MuJoCo through host/record.py and host/hostframe.py: they are imported
# where they run (document, make), so the real machine's process imports this module without the simulator (10-C10, 07 F4).

NAME = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.-]{0,63}$")
RESERVED = {"index"}  # the run list's own file (index.json)


def tape_path(name: str) -> Path:
    return paths.tapes_dir() / f"{name}.tape.jsonl.gz"


def doc_path(name: str) -> Path:
    return paths.runs_dir() / f"{name}.json"


def stamp_name(machine: str, script: str) -> str:
    return f"real-{machine.replace(':', '-').replace('/', '-')}-{script}-{time.strftime('%m%d-%H%M%S')}"


class Recording:
    """The tap on a host while a script runs (attach and detach under the tick's lock: host/realrun.py)."""

    def __init__(self, name: str, label: str, meta: dict):
        if not NAME.match(name) or name in RESERVED:
            raise ValueError(f"record name {name!r}: letters, digits, _ - . (a file name), at most 64, not {sorted(RESERVED)}")
        if tape_path(name).exists() or doc_path(name).exists():
            raise ValueError(f"record name {name!r}: a recording of that name is there: choose another")
        self.name, self.label, self.meta, self.trim = name, label, meta, None
        self._tap, self._host = Recorder(), None
        self.sent: list = []  # (link s, crank angles sent) per tick, while the run is on (host/realrun.py sent_log)
        self._runner, self._mark = None, None

    def attach(self, host, machine, runner=None) -> None:
        """Tap `host`; with `runner` (host/realrun.py) also its sent angles, the loop's counters from here, and the rate. The machine's
        firmware id and config crc as the G474 last reported them (what the run is a run of)."""
        self._host = host
        self._tap.attach(host, machine)
        msg = getattr(machine, "msg", None)
        self.meta |= {"fw": None if msg is None else int(msg.fw), "cfg": None if msg is None else int(msg.cfg)}
        if runner is not None:
            self._runner, self._mark = runner, runner.mark()
            runner.sent_log = self.sent
            self.meta["rate"] = float(runner.rate)

    def detach(self) -> None:
        host = self._host
        assert host is not None
        host.__dict__.pop("tick", None)  # (the tap's wrappers were instance attributes over the class's methods)
        host.__dict__.pop("frame", None)
        self.trim = None if host.trim is None else host.trim.copy()
        if self._runner is not None:
            self._runner.sent_log = None
            self.meta["loop"] = self._runner.since(self._mark)  # the loop over this run: lateness (ms), overruns, skipped, ticks

    def run(self) -> Run:
        return self._tap.run()


def document(rig: dict, run: Run, trim, name: str, label: str, meta: dict, sent: list | None = None) -> dict:
    """The hwc.run/1 document of `run` (ident/log.py Run): see the module's doc; host/record.py's run_doc puts it together.
    `sent` (the runner's per-tick (t, angles), when there is one; else the run's own `sent_log`): extra.sent, one row per sample, the
    angles the host sent that tick."""
    from host.record import FPS, run_doc, setpoint_joints  # noqa: PLC0415 (MuJoCo: host/record.py -> balance/plant.py)

    from .hostframe import Aim  # noqa: PLC0415 (MuJoCo: host/hostframe.py -> host/plan.py)

    sent = run.sent_log if sent is None else sent
    dt = float(np.median(np.diff(run.tick_t)))
    step = max(1, round(1 / FPS / dt))
    idx = np.arange(0, len(run.tick_t), step)
    ref, aim = Host(rig), Aim(rig)
    trim = np.zeros(6) if trim is None else np.asarray(trim, float)
    pose, last = [], ZERO.copy()
    for i in idx:
        q = run.read_q[i] + trim
        last = ref.fk(q) if np.isfinite(q).all() else last  # (a read not there yet: the pose before)
        pose.append(last)
    q6: list = []
    for p in pose:
        q6.append(aim.target(p) or (q6[-1] if q6 else aim.target(ZERO)))
    qs = np.unwrap(np.array(q6), axis=0)
    sp = run.setpoint[idx]
    doc = run_doc(rig, name=name, label=label, fps=round(1 / (dt * step), 1), t=np.round(run.tick_t[idx] - run.tick_t[0], 5).tolist(),
                  q=joints.rounded(qs), pose=[np.round(p, 4).tolist() for p in pose], setpoint=np.round(sp, 4).tolist(),
                  setpoint_joints=joints.rounded(setpoint_joints(rig, sp)), meta={**meta, "kind": "script", "trim": trim.tolist()})
    if sent is not None:
        st, sq = np.array([t for t, _ in sent]), np.array([q for _, q in sent], float).reshape(-1, 6)
        if len(st) == len(run.tick_t) and np.array_equal(st, run.tick_t):
            doc["extra"]["sent"] = np.round(sq[idx], 6).tolist()  # (the samples' rows: the sent angles, rad, as the host sent them)
        else:  # the tap and the sends disagree: the run is still recorded, without the sent angles, and says so
            doc["meta"]["sent_mismatch"] = [len(st), len(run.tick_t)]
    return doc


def make(run: Run, trim, name: str, label: str, meta: dict, out: str, sent: list | None = None, tapes: str | None = None) -> dict:
    """The recording's files, made in the certify worker (host/certify.py Walks.save_run): the tape (the record: an exclusive write, a name
    taken is a FileExistsError) and the hwc.run/1 document the replay page plays, from the same Run (hwc.run.write checks it against the
    rig's robot document; the run list, index.json, made again) -> {name, path, samples}. meta.git and meta.calibration_sha (the source's
    commit, the calibration file as it is now) come from the tape's provenance builder, the same as a legs run's header. `out` and `tapes`
    (default: this process's paths.tapes_dir()) are the session's folders, passed in: the certify worker is a process started once, its
    environment the first session's (11-30: a test's SP2_STATE_DIR set later sent its tape elsewhere and the recording never came)."""
    from hwc import run as hwcrun  # noqa: PLC0415

    from . import robotjson  # noqa: PLC0415
    from .realsession import rig_of  # noqa: PLC0415

    rig, out_dir = rig_of(), Path(out)
    tpath = tape_path(name) if tapes is None else Path(tapes) / f"{name}.tape.jsonl.gz"
    tpath.parent.mkdir(parents=True, exist_ok=True)
    out_dir.mkdir(parents=True, exist_ok=True)
    meta = {**meta, "git": tape.static_provenance()["git"], "calibration_sha": tape.calibration_identity()["calibration_sha"]}
    hdr = tape.header("script", channels=SCRIPT_CHANNELS, machine=meta["machine"], scale=None, hz=meta.get("rate"), fw=meta.get("fw"),
                      cfg=meta.get("cfg"), name=name, label=label, script=meta.get("script"), params=meta.get("params"),
                      ended=meta.get("ended"), script_t0=meta.get("script_t0"))
    write_run(tpath, hdr, run, trim=trim, loop=meta.get("loop"), ended=meta.get("ended"), sent=sent)
    tape_meta = {"file": tpath.name, "sha256": hashlib.sha256(tpath.read_bytes()).hexdigest(), "schema": tape.SCHEMA}
    doc = document(rig, run, trim, name, label, {**meta, "tape": tape_meta}, sent)
    path = hwcrun.write(out_dir / f"{name}.json", doc, robotjson.robot_of(rig))
    hwcrun.write_index(out_dir)
    return {"name": name, "path": str(path), "samples": len(doc["t"])}


def save_soon(live, rec: Recording, ended: str) -> None:
    """The file is made in the certify worker (`make`), told to the pages when it is written, or why not (a recording that cannot be made is
    told, not the session's end). Here only the run's arrays are taken from the tap."""
    from . import certify  # noqa: PLC0415

    def told(f) -> None:
        try:
            live._out({"type": "recorded", **f.result(), "ended": ended})
        except Exception as e:  # noqa: BLE001
            live._out({"type": "error", "message": f"record {rec.name}: {type(e).__name__}: {e}"})
    try:
        walks = certify.worker(live.session.ready()[0].signature)
        walks.call("save_run", rec.run(), rec.trim, rec.name, rec.label, {**rec.meta, "ended": ended}, str(paths.runs_dir()), rec.sent,
                   str(paths.tapes_dir())).add_done_callback(told)
    except Exception as e:  # noqa: BLE001
        live._out({"type": "error", "message": f"record {rec.name}: {type(e).__name__}: {e}"})
