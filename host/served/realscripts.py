"""The scripts the served machine (host/served/reallive.py, `--machine emu|real:<dev>`) runs: Excite, and the generated wave, brown, chirp (host/scriptgen.py).

A script here is host/scripts.py's `Script`: a trajectory as offsets about home, a duration. The real machine runs it as `Run`
(host/scripts.py ScriptRun's own mode: the certified way home first, then the trajectory about home), the simulated one offline as the
host's `Follow` of the same trajectory (tests/test_real_scripts.py): one function, so a script validated on the simulated machine is
the one the real one is given. What a real run is held to, at its start (`start`):

- the machine is on and its pose known (Session.require_on); no script is already running;
- the whole trajectory, sampled at the host's tick, is asked of the motion space (the stream's FAST wall; a pose it refuses is a refusal naming
  the time) and its way home (Session.way_home) is certified too, both in the certify worker's process (host/safety/certify.py: on this process's
  GIL they made the tick 1-5 ms late for seconds);
- its scale is within the ladder (`max_scale`: at most RUNG × the largest scale this server session has run to its end, from FIRST_SCALE, up to 1);
- it is the lease holder's (host/served/realcmd.py), and ends in a Hold at home the moment it is over (`RealLive._watch`), or when its page is
  gone, a Stop comes, or the machine leaves `on`.

Excite(scale, secs, taper) is host/excite.py's stream (the multisine, then big squares, then small ones: docs/bringup.md §3) about
home, shrunk by `scale` (the dry-run ladder: 0.25, 0.4, then 1), cut at `secs` and faded out over the last `taper` s so that it ends at
home. `{type: script, name: excite, scale, secs, taper}` runs it, `{type: record, script: excite, name, …}` runs it and records it."""

from __future__ import annotations

import math
import threading
from collections.abc import Mapping
from typing import Any

import numpy as np
from numpy.typing import ArrayLike, NDArray

from host.excite import home as stream_home

from .. import scriptgen
from ..safety import certify
from ..safety.ladder import FIRST_SCALE, RUNG, max_scale, scale_ok  # the ladder (host/safety/ladder.py); max_scale re-exported for tests/test_real_scripts.py
from ..policy import CERTIFY_S
from ..posehold import pose_hold
from ..scriptrun import ScriptRun
from ..scripts import EXCITE_DEFAULTS, MIN_TAPER, REAL, REGISTRY as _REGISTRY, VMAX, Progress, Script, excite, smoothstep  # noqa: F401 (the one table)

DEFAULTS = EXCITE_DEFAULTS  # the one table (host/scripts.py REGISTRY)
LIMIT = CERTIFY_S  # s a certification call may take (the worker builds its collider first: ~10 s cold); a start makes two
QUANT = np.array([0.05, 0.05, 0.05, 0.02, 0.02, 0.02])  # mm, deg: poses closer than this are one question to the motion space


REGISTRY = {n: e.make() for n, e in _REGISTRY.items() if REAL <= e.kinds}  # what hello's `scripts` lists (the label): the real machine's entries
POSE_HOLD = "pose-hold"  # the camera stage's poses through the hub (host/posehold.py): a min-jerk move to each, a measured dwell
KNOWN = (*REGISTRY, POSE_HOLD)  # the script names a command may name


INTS = ("mix", "seed")


def known(name) -> str:
    """`name` if it is a script this machine runs, else ValueError naming them."""
    if name not in KNOWN:
        raise ValueError(f"script {name!r}: one of {list(KNOWN)}")
    return name


def params(name: str, msg: dict) -> dict:
    """A registry script's numbers from a command (the defaults for any left out; `amp` one number or six; `vmax` deg/s of crank, 0: the
    host's ceiling, excite's default); ValueError: unknown, not numbers."""
    if name not in REGISTRY:
        raise ValueError(f"script {name!r}: one of {list(REGISTRY)}")
    out = {k: msg.get(k, v) for k, v in {**_REGISTRY[name].defaults, "vmax": 0.0 if name == "excite" else VMAX}.items()}
    for k, v in out.items():
        vs = v if k == "amp" and isinstance(v, list) and len(v) == 6 else [v]
        if any(isinstance(x, bool) or not isinstance(x, (int, float)) for x in vs):
            raise ValueError(f"{name} {k}: {'one number or six' if k == 'amp' else 'a number'}")
    if not 0 <= out["vmax"] < math.inf:  # the wire's entry: a negative or non-finite vmax is refused here, not certified
        raise ValueError(f"{name} vmax: a finite number >= 0 (deg/s; 0: the host's ceiling), got {out['vmax']!r}")
    return {k: (int(v) if k in INTS else [float(x) for x in v] if isinstance(v, list) else float(v)) for k, v in out.items()}


def params_for(name: str, msg: dict) -> dict:
    """A run's own numbers: a registry script's (params) or pose-hold's (its poses about home, mm and deg, and its dwell and move, s)."""
    if name != POSE_HOLD:
        return params(name, msg)
    try:
        poses = [[float(x) for x in p] for p in msg.get("poses", [])]
        dwell, move = float(msg.get("dwell", 2.0)), float(msg.get("move", 2.0))
    except (TypeError, ValueError) as e:
        raise ValueError(f"pose-hold: poses (six numbers each, mm and deg about home), dwell and move (s): {e}") from e
    if not poses:
        raise ValueError("pose-hold: poses: at least one pose (six numbers each, mm and deg about home)")
    return {"poses": poses, "dwell": dwell, "move": move}


def build(name: str, p: Mapping[str, Any]) -> Script:
    """The script `name` with its run's numbers `p`, not yet held to the speed cap (the certify worker builds it from the same dict)."""
    if known(name) == POSE_HOLD:
        return pose_hold(p["poses"], p["dwell"], p["move"])
    return _REGISTRY[name].make(**{k: v for k, v in p.items() if k != "vmax"})


def trajectory(script: Script, home: ArrayLike, rate: float) -> tuple[list[float], list[NDArray[np.float64]]]:
    """(times, poses) of `script` about `home` at the host's tick, the poses closer together than QUANT left out: what the motion space is asked."""
    seen, times, poses = set(), [], []
    for i in range(int(script.duration * rate) + 1):
        pose = np.asarray(home, float) + script.trajectory(i / rate)
        if (key := tuple(np.round(pose / QUANT).astype(int))) not in seen:
            seen.add(key)
            times.append(i / rate)
            poses.append(pose)
    return times, poses


def _ask(walks, name: str, *args, watch: certify.Watch | None = None):
    """`walks.call(name, *args)` and its answer within LIMIT s. Past it the call is cancelled (the worker stops it at its next sample) and, if it is
    still running after certify.GRACE, its child is restarted (host/safety/certify.py Certifier does the same): the next start does not queue behind it.
    `watch`: told the call and its progress (what the frames say while it runs)."""
    f = walks.call(name, *args, progress=None if watch is None else watch.progress)
    if watch is not None:
        watch.future = f
    try:
        return f.result(LIMIT)
    except TimeoutError:
        walks.cancel(f)

        def restart() -> None:
            if not f.done() and walks.running == f.id:
                walks.restart()
        threading.Timer(certify.GRACE, restart).start()
        raise


def certified(walks, name: str, params: dict, home, rate: float):
    """The script's whole trajectory in the motion space and its fastest crank, settled in the certify worker (host/safety/certify.py: its own process,
    so the host's tick keeps its time) or ValueError. -> (what `Session.way_home` plans the way home with (also in the worker), the check:
    {peak, cap} deg/s, k the slow-down the cap needs (1: none))."""
    try:
        got = _ask(walks, "script_check", name, params, np.asarray(home, float).tolist(), rate)
    except Exception as e:  # a worker that failed or is not there is a refusal, not a run
        raise ValueError(f"{name}: not certified ({type(e).__name__}: {e})") from e
    if (bad := got["bad"]) is not None:
        raise ValueError(f"{name} {params}: leaves the motion space at {bad[0]:.2f} s (pose {np.round(bad[1], 2).tolist()}): not run")
    return (lambda start, target, r: _ask(walks, "plan_home", start, target, r)), got


def start(live, page, name, msg: dict, recording=None) -> None:
    """A script's start, refused (ValueError) before anything changes: a known name, the machine on, nothing running, the whole trajectory
    and the way home in the motion space. Then it is the host's, under `page`'s lease (and `recording`, if any, taps the host)."""
    known(name)
    s = live.session
    if isinstance(s.host.mode, ScriptRun):
        raise ValueError("a script is running: Stop it first")
    s.require_on()
    pr = params_for(name, msg)
    script = build(name, pr)
    # a pose-hold runs its calibration poses at the first rung: each pose is still certified in the motion space
    scale = scale_ok(pr.get("scale", FIRST_SCALE), max_scale(live.completed),
                     name, f" now ({RUNG:g} × the largest run to its end this session, {live.completed:g}; first rung {FIRST_SCALE:g})")
    p = s.ready()[0]
    if not np.allclose(p.home, stream_home()):
        raise ValueError("the twin's home is not the stream's (host/excite.py home): not run")
    epoch = live._stop_epoch  # (a Stop from now on voids this run, even after an Enable: `drive`)
    with s.runner.lock:
        since = s.host.setpoint.copy()  # (what the certification starts from: `drive` looks at it again)
    plan, got = certified(certify.worker(p.signature), name, pr, p.home, s.runner.rate)
    way = s.way_home(plan)
    script = scriptgen.stretched(script, got["k"])  # the speed and acceleration caps (scriptgen.speed): the same path, slower
    t0 = s.runner.next
    if recording is not None:  # the script's own time 0, host s (after the way home): the recording's windows are cut from it
        recording.meta["script_t0"] = t0 + way.T
    live.drive(page, ScriptRun(name, way, t0, script=script, scale=scale), recording, since, epoch)
    s.mode = "script"
    s.log.add("script", name=name, **pr, peak=round(got["peak"], 1), cap=round(got["cap"], 1), slowed=round(got["k"], 3), accel=round(got.get("accel", 0.0)))


def stop(live) -> None:
    """stopScript: a running script ends in a Hold where the host is (nothing running: refused)."""
    if not isinstance(live.session.host.mode, ScriptRun):
        raise ValueError("Stop: no script is running")
    live.hold(keep_label=True)
