"""The scripts the served machine (host/reallive.py, `--machine emu|real:<dev>`) runs: Excite.

A script here is host/scripts.py's `Script`: a trajectory as offsets about home, a duration. The real machine runs it as `Run`
(host/scripts.py ScriptRun's own mode: the certified way home first, then the trajectory about home), the simulated one offline as the
host's `Follow` of the same trajectory (tests/test_real_scripts.py): one function, so a script validated on the simulated machine is
the one the real one is given. What a real run is held to, at its start (`start`):

- the machine is on and its pose known (Session.require_on); no script is already running;
- the whole trajectory, sampled at the host's tick, is asked of the motion space (the stream's FAST wall; a pose it refuses is a refusal naming
  the time) and its way home (Session.way_home) is certified too, both in the certify worker's process (host/certify.py: on this process's
  GIL they made the tick 1-5 ms late for seconds);
- its scale is within the ladder (`max_scale`: at most RUNG × the largest scale this server session has run to its end, from FIRST_SCALE, up to 1);
- it is the lease holder's (host/realcmd.py), and ends in a Hold at home the moment it is over (`RealLive._watch`), or when its page is
  gone, a Stop comes, or the machine leaves `on`.

Excite(scale, secs, taper) is ident/servo.py's stream (the multisine, then big squares, then small ones: docs/bringup.md §3) about
home, shrunk by `scale` (the dry-run ladder: 0.25, 0.4, then 1), cut at `secs` and faded out over the last `taper` s so that it ends at
home. `{type: script, name: excite, scale, secs, taper}` runs it, `{type: record, script: excite, name, …}` runs it and records it."""

from __future__ import annotations

import threading

import numpy as np

from ident import servo
from ident.calibrate import HOME

from . import certify
from .ladder import FIRST_SCALE, RUNG, max_scale  # the ladder (host/ladder.py); max_scale re-exported for tests/test_real_scripts.py
from .policy import CERTIFY_S
from .posehold import pose_hold
from .scripts import Script, ScriptRun, smoothstep

DEFAULTS = {"scale": 0.25, "secs": 6.0, "taper": 1.0}
LIMIT = CERTIFY_S  # s a certification call may take (the worker builds its collider first: ~10 s cold); a start makes two
MIN_TAPER = 0.2  # s: a script ends in a fade to home (a cut at full amplitude is a step the drives would take as one)
QUANT = np.array([0.05, 0.05, 0.05, 0.02, 0.02, 0.02])  # mm, deg: poses closer than this are one question to the motion space


def excite(scale: float, secs: float, taper: float) -> Script:
    """ident/servo.py's excite about home, `scale` of it, `secs` long, faded out over the last `taper` s (ValueError: out of range)."""
    if not 0 < scale <= 1:
        raise ValueError(f"excite scale {scale!r}: want 0 < scale ≤ 1")
    if not 0 < secs <= servo.T_END:
        raise ValueError(f"excite secs {secs!r}: want 0 < secs ≤ {servo.T_END:g} (the stream's length)")
    if not MIN_TAPER <= taper <= secs:
        raise ValueError(f"excite taper {taper!r}: want {MIN_TAPER:g} ≤ taper ≤ secs (it ends faded out, at home)")

    def trajectory(t: float) -> np.ndarray:
        return (1.0 - smoothstep((t - (secs - taper)) / taper)) * (servo.excite(t, scale) - HOME)
    return Script(f"Excite ×{scale:g}, {secs:g} s, taper {taper:g} s", trajectory, secs)


REGISTRY = {"excite": excite(**DEFAULTS)}  # what hello's `scripts` lists (the label)
POSE_HOLD = "pose-hold"  # the camera stage's poses through the hub (host/posehold.py): a min-jerk move to each, a measured dwell
KNOWN = (*REGISTRY, POSE_HOLD)  # the script names a command may name


def params(msg: dict) -> dict:
    """Excite's numbers from a command (the defaults for any left out); ValueError: not numbers."""
    out = {k: msg.get(k, v) for k, v in DEFAULTS.items()}
    if bad := [k for k, v in out.items() if isinstance(v, bool) or not isinstance(v, (int, float))]:
        raise ValueError(f"excite {', '.join(bad)}: numbers")
    return {k: float(v) for k, v in out.items()}


def params_for(name: str, msg: dict) -> dict:
    """A run's own numbers: excite's (params) or pose-hold's (its poses about home, mm and deg, and its dwell and move, s)."""
    if name != POSE_HOLD:
        return params(msg)
    try:
        poses = [[float(x) for x in p] for p in msg.get("poses", [])]
        dwell, move = float(msg.get("dwell", 2.0)), float(msg.get("move", 2.0))
    except (TypeError, ValueError) as e:
        raise ValueError(f"pose-hold: poses (six numbers each, mm and deg about home), dwell and move (s): {e}") from e
    if not poses:
        raise ValueError("pose-hold: poses: at least one pose (six numbers each, mm and deg about home)")
    return {"name": POSE_HOLD, "poses": poses, "dwell": dwell, "move": move}


def build(p: dict) -> Script:
    """The script a run's numbers name (the certify worker builds it from the same dict)."""
    return pose_hold(p["poses"], p["dwell"], p["move"]) if p.get("name") == POSE_HOLD else excite(**p)


class Run(ScriptRun):
    """Host mode: the certified way home, then `script` about it (host/scripts.py ScriptRun, with the script given, not looked up)."""

    def __init__(self, name: str, script: Script, home_plan, t0: float, scale: float = 0.0):
        self.name, self.script, self.home, self.t0, self.scale = name, script, home_plan, t0, scale

    def over(self, t: float) -> bool:
        return self.elapsed(t) >= self.script.duration

    def state(self, t: float) -> dict:
        """The frame's `script` (host/report.py's: name, s into the script, its length)."""
        return {"name": self.name, "elapsed": round(self.elapsed(t), 3), "T": self.script.duration}


def trajectory(script: Script, home, rate: float) -> tuple[list[float], list]:
    """(times, poses) of `script` about `home` at the host's tick, the poses closer together than QUANT left out: what the motion space is asked."""
    seen, times, poses = set(), [], []
    for i in range(int(script.duration * rate) + 1):
        pose = np.asarray(home, float) + script.trajectory(i / rate)
        if (key := tuple(np.round(pose / QUANT).astype(int))) not in seen:
            seen.add(key)
            times.append(i / rate)
            poses.append(pose)
    return times, poses


def check_trajectory(mover, call, params: dict, home, rate: float):
    """(time s, pose) of the first pose of Excite(**params) about `home` that the motion space refuses (the stream's FAST wall), None: all in.
    Sampled and asked in the certify worker (host/certify.py Walks), off the session's GIL: the host's tick is not made late by seconds of it."""
    from space.space import FAST  # noqa: PLC0415 — in the worker only

    times, poses = trajectory(build(params), home, rate)
    mover.reset()
    for t, pose in zip(times, poses, strict=True):
        if call.cancelled() or mover.check(pose, FAST) is not None:
            return t, pose.tolist()
    return None


def script_report(rig: dict, params: dict, home, rate: float) -> dict:
    """The certified trajectory's planpeak report (host/planpeak.py trajectory_report), sampled at every host tick (the certify result of a
    script: realscripts.start tells its page with it)."""
    from . import planpeak  # noqa: PLC0415
    from .dynamics import Dynamics  # noqa: PLC0415

    script = build(params)
    times = [i / rate for i in range(int(script.duration * rate) + 1)]
    poses = [np.asarray(home, float) + script.trajectory(t) for t in times]
    return planpeak.trajectory_report(Dynamics(rig), rate, times, poses)


def _ask(walks, name: str, *args):
    """`walks.call(name, *args)` and its answer within LIMIT s. Past it the call is cancelled (the worker stops it at its next sample) and, if it is
    still running after certify.GRACE, its child is restarted (host/certify.py Certifier does the same): the next start does not queue behind it."""
    f = walks.call(name, *args)
    try:
        return f.result(LIMIT)
    except TimeoutError:
        walks.cancel(f)

        def restart() -> None:
            if not f.done() and walks.running == f.id:
                walks.restart()
        threading.Timer(certify.GRACE, restart).start()
        raise


def certified(walks, params: dict, home, rate: float):
    """The script's whole trajectory in the motion space, settled in the certify worker (host/certify.py: its own process, so the host's tick
    keeps its time) or ValueError. -> what `Session.way_home` plans the way home with (also in the worker)."""
    try:
        bad = _ask(walks, "script_check", params, np.asarray(home, float).tolist(), rate)
    except Exception as e:  # noqa: BLE001 — (a worker that failed or is not there is a refusal, not a run)
        raise ValueError(f"excite: not certified ({type(e).__name__}: {e})") from e
    if bad is not None:
        raise ValueError(f"excite {params}: leaves the motion space at {bad[0]:.2f} s (pose {np.round(bad[1], 2).tolist()}): not run")
    return lambda start, target, r: _ask(walks, "plan_home", start, target, r)


def start(live, page, name, msg: dict, recording=None) -> None:
    """A script's start, refused (ValueError) before anything changes: a known name, the machine on, nothing running, the whole trajectory
    and the way home in the motion space. Then it is the host's, under `page`'s lease (and `recording`, if any, taps the host)."""
    if name not in KNOWN:
        raise ValueError(f"script {name!r}: one of {list(KNOWN)}")
    s = live.session
    if isinstance(s.host.mode, Run):
        raise ValueError("a script is running: Stop it first")
    s.require_on()
    pr = params_for(name, msg)
    script = build(pr)
    scale = pr.get("scale", FIRST_SCALE)  # a pose-hold runs its calibration poses at the first rung: each pose is still certified in the motion space
    if scale > max_scale(live.completed):
        raise ValueError(f"{name} scale {scale:g}: the ladder allows at most {max_scale(live.completed):.3g} now "
                         f"({RUNG:g} × the largest run to its end this session, {live.completed:g}; first rung {FIRST_SCALE:g})")
    p = s.ready()[0]
    if not np.allclose(p.home, HOME):
        raise ValueError("the twin's home is not the stream's (ident/calibrate.py HOME): not run")
    epoch = live._stop_epoch  # (a Stop from now on voids this run, even after an Enable: `drive`)
    with s.runner.lock:
        since = s.host.setpoint.copy()  # (what the certification starts from: `drive` looks at it again)
    way = s.way_home(certified(certify.worker(p.signature), pr, p.home, s.runner.rate))
    rep = _ask(certify.worker(p.signature), "script_report", pr, np.asarray(p.home, float).tolist(), s.runner.rate)
    t0 = s.runner.next
    if recording is not None:  # the script's own time 0, host s (after the way home): the recording's windows are cut from it
        recording.meta["script_t0"] = t0 + way.T
    live.drive(page, Run(name, script, way, t0, scale), recording, since, epoch)
    live._out({"type": "certified", "to": page, "script": name, "T": script.duration, **rep})
    s.mode = "script"
    s.log.add("script", name=name, **pr)


def stop(live) -> None:
    """stopScript: a running script ends in a Hold where the host is (nothing running: refused)."""
    if not isinstance(live.session.host.mode, Run):
        raise ValueError("Stop: no script is running")
    live.hold(keep_label=True)
