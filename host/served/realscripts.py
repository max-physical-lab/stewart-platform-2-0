"""The scripts the served machine (host/served/reallive.py, `--machine emu|real:<dev>`) runs: Excite, and the generated wave, brown, chirp (host/session/scriptgen.py).

A script here is host/session/scripts.py's `Script`: a trajectory as offsets about home, a duration. The real machine runs it as `Run`
(host/session/scripts.py ScriptRun's own mode: the certified way home first, then the trajectory about home), the simulated one offline as the
host's `Follow` of the same trajectory (tests/test_real_scripts.py): one function, so a script validated on the simulated machine is
the one the real one is given. What a real run is held to, at its start (`start`):

- the machine is on and its pose known (Session.require_on); no script is already running;
- the whole trajectory, sampled at the host's tick, is asked of the motion space (the stream's FAST wall; a pose it refuses is a refusal naming
  the time) and its way home (Session.way_home) is certified too, both in the certify worker's process (host/safety/certify.py: on this process's
  GIL they made the tick 1-5 ms late for seconds);
- its scale is within the ladder (`max_scale`: at most RUNG × the largest scale this server session has run to its end, from FIRST_SCALE, up to 1);
- it is the lease holder's (host/served/realcmd.py), and ends in a Hold at home the moment it is over (`RealLive.watchdog`), or when its page is
  gone, a Stop comes, or the machine leaves `on`.

Excite(scale, secs, taper) is host/rules/excite.py's stream (the multisine, then big squares, then small ones: docs/bringup.md §3) about
home, shrunk by `scale` (the dry-run ladder: 0.25, 0.4, then 1), cut at `secs` and faded out over the last `taper` s so that it ends at
home. `{type: script, name: excite, scale, secs, taper}` runs it, `{type: record, script: excite, name, …}` runs it and records it."""

from __future__ import annotations

import math
import threading
from collections.abc import Mapping
from typing import Any

import numpy as np

from host.cal import zerogate
from host.rules.excite import home as stream_home

from host.rules import scriptmath
from ..safety import admission, certify
from ..safety.ladder import FIRST_SCALE, RUNG, max_scale, scale_ok  # the ladder (host/safety/ladder.py); max_scale re-exported for tests/test_real_scripts.py
from host.session.policy import CERTIFY_S
from host.session.posehold import pose_hold
from host.session.host import Hold
from host.session.scriptrun import ScriptRun
from . import routinerun
from host.rules.scriptmath import Script
from host.session.scripts import EXCITE_DEFAULTS, REAL, REGISTRY as _REGISTRY, VMAX

DEFAULTS = EXCITE_DEFAULTS  # the one table (host/session/scripts.py REGISTRY)
LIMIT = CERTIFY_S  # s a certification call's worker may say nothing (worker.CallFuture.answer): its walk tells its progress, so only a stuck one is cut, however long the walk (#416)


REGISTRY = {n: e.make() for n, e in _REGISTRY.items() if REAL <= e.kinds}  # what hello's `scripts` lists (the label): the real machine's entries
POSE_HOLD = "pose-hold"  # the camera stage's poses through the hub (host/session/posehold.py): a min-jerk move to each, a measured dwell
ROUTINE = (
    routinerun.NAME
)  # a saved routine (host/served/routinerun.py): its own numbers, its own start; not in REGISTRY (hello.scripts lists only the registry's)
KNOWN = (*REGISTRY, POSE_HOLD, ROUTINE)  # the script names a command may name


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


CHECK_SHARE = (0.0, 0.9)  # a script start's percent (the whole certification, `certify.Watch`): its check is most of the run (docs/process/449-run-latency.md)
WAY_SHARE = (0.9, 1.0)  # ... and its way home the rest


class CertifyTimeout(ValueError):
    """A certification call whose worker said nothing for LIMIT s (what `ask` raises for it; its text says so)."""


def ask(walks, name: str, *args, watch: certify.Watch | None = None, share: tuple[float, float] = (0.0, 1.0)):
    """`walks.call(name, *args)` and its answer, while the worker keeps talking (no word for LIMIT s: stuck). Then the call is cancelled (the worker stops it at its next sample) and, if it is
    still running after certify.GRACE, its child is restarted (host/safety/certify.py Certifier does the same): the next start does not queue behind it.
    `watch`: told the call and its progress (what the frames say while it runs); a Stop that came during it (watch.stopped) is a refusal here,
    whatever the call returned or raised (a call cancelled before it started raises its own words): nothing it certified is installed."""
    gen = None if watch is None else watch.begin(share)
    f = walks.call(name, *args, progress=None if watch is None else (lambda stage, fraction: watch.progress(stage, fraction, gen)))
    if watch is not None:
        watch.attach(f)
    try:
        got = f.answer(LIMIT)
    except TimeoutError as e:
        walks.cancel(f)

        def restart() -> None:
            if not f.done() and walks.running == f.id:
                walks.restart()

        threading.Timer(certify.GRACE, restart).start()
        raise CertifyTimeout(f"{name}: not certified: the certify worker said nothing for {LIMIT:g} s (stuck): not run") from e
    except Exception:
        if watch is not None and watch.stopped:
            raise ValueError(f"{name}: not run: a Stop came while it was certified") from None
        raise
    if watch is not None and watch.stopped:
        raise ValueError(f"{name}: not run: a Stop came while it was certified")
    if watch is not None:
        watch.finish(gen)
    return got


def certified(walks, name: str, params: dict, home, rate: float, rig: dict, watch: certify.Watch | None = None, samples=None):
    """The script's whole trajectory in the motion space and its fastest crank, settled in the certify worker (host/safety/certify.py: its own process,
    so the host's tick keeps its time) or ValueError. -> (what `Session.way_home` plans the way home with (also in the worker, about `rig`: the
    session's twin's rig, the one the planner and the judge use), the check: {peak, cap} deg/s, k the slow-down the cap needs (1: none)). `samples`: a routine's table, given to the worker whole (not a path to read)."""
    try:
        got = ask(walks, "script_check", name, params, np.asarray(home, float).tolist(), rate, samples, watch=watch, share=CHECK_SHARE)
    except CertifyTimeout:
        raise
    except Exception as e:  # a worker that failed or is not there is a refusal, not a run
        if watch is not None and watch.stopped:
            raise ValueError(f"{name}: not run: a Stop came while it was certified") from None
        raise ValueError(f"{name}: not certified ({type(e).__name__}: {e})") from e
    if (refused := admission.refusal(name, params, got)) is not None:
        raise refused
    return (lambda start, target, r: ask(walks, "plan_home", start, target, r, rig, watch=watch, share=WAY_SHARE)), got


def start(live, page, name, msg: dict, recording=None, loaded: routinerun.Loaded | None = None) -> None:
    """A script's start, refused (ValueError) before anything changes: a known name, the machine on, nothing running, the whole trajectory
    and the way home in the motion space. Then it is the host's, under `page`'s lease (and `recording`, if any, taps the host).
    A routine (`name` "routine") is `loaded` once by the command (routinerun.resolve; here when a start came through another door), is not a rung of the
    ladder (its scale is 0: `completed` never moves), is refused rather than slowed past its limits (routinerun.refuse) and is always recorded.
    Both certifications are said in the frames (`certifying`: kind script, or record when recorded, and the name); a Stop during them refuses it."""
    known(name)
    if name == ROUTINE and recording is None:
        raise ValueError("a routine is always recorded: start it through the script command (host/served/realcmd.py record)")
    s = live.session
    if isinstance(s.host.mode, ScriptRun):
        raise ValueError("a script is running: Stop it first")
    s.require_on()
    if (why := zerogate.gate(live)) is not None:  # a script drives: its zeros are checked first (host/calrun/zerocheck.py)
        raise ValueError(f"script: {why}")
    if name == ROUTINE:
        loaded = loaded or routinerun.resolve(msg)
        pr, script, scale = loaded.params, loaded.script(), 0.0
    else:
        pr = params_for(name, msg)
        script = build(name, pr)
        # a pose-hold runs its calibration poses at the first rung: each pose is still certified in the motion space
        scale = scale_ok(
            pr.get("scale", FIRST_SCALE),
            max_scale(live.completed),
            name,
            f" now ({RUNG:g} × the largest run to its end this session, {live.completed:g}; first rung {FIRST_SCALE:g})",
        )
    p = s.ready()[0]
    if not np.allclose(p.home, stream_home()):
        raise ValueError("the twin's home is not the stream's (host/rules/excite.py home): not run")
    epoch = live.admitted_epoch()  # (a Stop after this command was admitted voids this run, even after an Enable: `drive`)
    with s.runner.lock:
        since = s.host.setpoint.copy()  # (what the certification starts from: `drive` looks at it again)
    watch = certify.Watch({"kind": "record" if recording is not None else "script", "name": name})
    live.planning = watch  # the frames' `certifying` while the two certifications run (host/served/realframe.py); a Stop cancels them, from here on
    try:
        walks = watch.worker = certify.worker(p.signature)  # (made under the Watch: a Stop while it is made is seen)
        if watch.stopped:
            raise ValueError(f"{name}: not run: a Stop came while it was certified")
        plan, got = certified(walks, name, pr, p.home, s.runner.rate, p.rig, watch, None if loaded is None else loaded.routine.samples)
        way = s.way_home(plan)
        if loaded is None:
            script = scriptmath.stretched(script, got["k"])  # the speed and acceleration caps (scriptmath.speed): the same path, slower
        else:
            routinerun.refuse(loaded, got, way.T)  # (a routine is never slowed: it is refused past its caps)
        t0 = s.runner.next
        if recording is not None:  # the script's own time 0, host s (after the way home): the recording's windows are cut from it
            recording.meta["script_t0"] = t0 + way.T
        live.drive(page, ScriptRun(name, way, t0, script=script, scale=scale), recording, since, epoch, label="script")
        s.log.add(
            "script", name=name, **pr, peak=round(got["peak"], 1), cap=round(got["cap"], 1), slowed=round(got["k"], 3), accel=round(got.get("accel", 0.0))
        )
    finally:  # (kept until the drive returns: a Stop in the gap before the install cancels the start, see stop)
        live.planning = None


def stop(live) -> None:
    """stopScript (every page's): what drives the host is held where it is, whichever mode it is (a script, a Go, a Stream, a Balance trial):
    a Hold at the setpoint, the trial ended as stopped. A certification under way (a start's or a Go's, its Watch set until its drive
    returns) is cancelled: its worker call stops at its next sample and what it returns is not installed (`ask` refuses the command), and
    the start is voided by its Stop epoch (`drive`) before the install, and a Stop that lands after the drive's check holds the mode the drive
    installed (its hold runs under the runner's lock, after the install). Nothing driving and nothing
    certifying: refused. A Stop while only a certification runs (nothing driving yet) cancels it and succeeds: there is nothing to hold, and the
    cancel is the stop. The words and this docstring say the same thing (pinned by test_certify_watch)."""
    watch = live.planning
    if watch is not None:
        watch.cancel()
    # The mode is read under the runner's lock, which drive holds from its epoch check through its install (round 11 #135): a Stop that lands
    # in that window waits for the install, so it sees the installed mode and holds it. A Hold read here means the drive has not installed yet,
    # and its check (the Stop's epoch bump came first) refuses it.
    with live.session.runner.lock:
        driving = _driving(live)
    if driving:
        live.hold(keep_label=True, stopped=True)
    elif watch is None:
        raise ValueError("Stop: no script is running")


def _driving(live) -> bool:
    """A mode that moves the host: anything but a Hold (or nothing)."""
    m = live.session.host.mode
    return m is not None and not isinstance(m, Hold)
