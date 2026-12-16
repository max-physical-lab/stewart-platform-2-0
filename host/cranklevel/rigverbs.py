"""The crank-level rig's `legs.*` verbs (type `legs`) on the Engine, run on the loop's lock between ticks.

    run(eng, action, args) -> str   the outcome in words; Refused (a ValueError) when the verb is not allowed now
    power(eng, action, leg)         the power verbs on this rig: the engine's own enable / release / stop, and the machine's reboot

The platform's release guard (host/served/realsession.py Session.power) is the platform's: a crank-level rig has no platform pose to judge
a release by, so a release is the machine's (the G474 refuses it over unknown legs by itself; that refusal is raised to the page)."""

from __future__ import annotations

import numpy as np

from host.safety import powerrules, powerview, recover
from host.cranklevel.rigengine import Engine, Tail
from host.base.refused import Refused
from host.base.rigdata import CRANK, MOVE_PEAK_MAX, MOVE_SPEED, TH_MAX, TH_MIN
from host.rules import streamband


def legs_of(v) -> list[int]:
    """'all', one leg, a list, or a comma string of legs (0-5)."""
    if v == "all" or v == ["all"]:
        return list(range(6))
    if isinstance(v, int):
        out = [v]
    elif isinstance(v, str):
        out = [int(x) for x in v.replace(" ", "").split(",") if x != ""]
    else:
        out = [int(x) for x in v]
    if not out or any(not 0 <= i < 6 for i in out):
        raise Refused(f"legs {v!r}: 0-5 (or all)")
    return out


def move(eng: Engine, args: dict, epoch: int) -> str:
    """`move{target, speed?, dry?, legs?}` on the crank-level rig: `target` one theta (deg: every leg in `legs`, default all) or six
    (deg: each leg its own, the legs in `legs` moving, the others holding). speed: a share (0,1] of the budget W = MOVE_PEAK_MAX deg/s
    (default MOVE_SPEED[CRANK], 7 deg/s); the move's peak is speed · W. dry: planned, not started."""
    tgt = args.get("target")
    try:
        if isinstance(tgt, (list, tuple)):
            th6 = np.array([float(x) for x in tgt], float)
            if th6.shape != (6,):
                raise ValueError("six thetas")
        elif tgt is None:
            raise ValueError("no target")
        else:
            th6 = np.full(6, float(tgt))
        speed = float(args.get("speed", MOVE_SPEED[CRANK]))
    except (KeyError, TypeError, ValueError) as e:
        raise Refused(
            f"move: target (deg: one theta, or six) and speed (a share of the budget) are numbers ({e!r})"
        ) from e
    legs = legs_of(args.get("legs", "all"))
    if not all(TH_MIN <= th6[i] <= TH_MAX for i in legs) or not 0 < speed <= 1:
        raise Refused(f"move: theta {TH_MIN:g}..{TH_MAX:g}, speed 0 < speed <= 1 (a share of {MOVE_PEAK_MAX:g} deg/s)")
    if args.get("dry") is True:
        _, _, T = eng.move_plan(legs, th6, speed)
        return f"planned: move {legs} -> {[round(float(th6[i]), 2) for i in legs]} in {T:.2f} s at speed {speed:g} (not started)"
    eng.start_move(legs, th6, speed, epoch)
    return f"move {legs} -> {[round(float(th6[i]), 2) for i in legs]}"


def script(eng: Engine, args: dict, epoch: int) -> str:
    """`script{name | traj, to?, peak?, gate?, dt?, cmd_sha1?, replay_of?}` on the crank-level rig: a run of the legs. The name is the
    registry's shape (arrive, roundtrip: `to`, `peak`); a sampled `traj` (N x 6 theta, `dt`) is a run of its own. Checked as before
    (crankmap.parse_start)."""
    traj = args.get("traj")
    name = args.get("name")
    if args.get("routine") is not None or name == "routine":
        raise Refused(
            "script routine: routines are the platform rig's (a path of the plate); the crank-level rig runs arrive, roundtrip or a traj"
        )
    if traj is not None:
        mode = "traj"
    elif name in ("arrive", "roundtrip"):
        mode = name
    else:
        raise Refused(f"script {name!r}: on the crank-level rig, arrive, roundtrip, or a traj")
    req = {k: args[k] for k in ("to", "peak", "gate", "dt", "cmd_sha1", "replay_of") if args.get(k) is not None}
    if traj is not None:
        req["traj"] = traj
    return eng.start_run({**req, "mode": mode}, epoch)


def stream(eng: Engine, args: dict, epoch: int) -> str:
    """`stream{target, omega?}` on the crank-level rig: the target theta (deg: one for every leg, or six). The legs follow it, velocity- and
    filtered by the one stream filter (host/rules/setpoint.py) on the rig's budget, at bandwidth `omega` (rad/s, host/rules/streamband.py; left out:
    the filter keeps its own); a re-target replaces the last. Refused under a move or a run."""
    tgt = args.get("target")
    if tgt is None:
        raise Refused("stream: target (deg: one theta, or six) is needed")
    try:
        th = np.array([float(x) for x in tgt], float) if isinstance(tgt, (list, tuple)) else float(tgt)
    except (TypeError, ValueError) as e:
        raise Refused(f"stream: target (deg: one theta, or six) is a number ({e!r})") from e
    if np.ndim(th) == 1 and np.shape(th) != (6,):
        raise Refused("stream: six thetas, or one")
    if not np.all((np.asarray(th) >= TH_MIN) & (np.asarray(th) <= TH_MAX)):
        raise Refused(f"stream: theta {TH_MIN:g}..{TH_MAX:g}")
    try:
        omega = None if args.get("omega") is None else streamband.check(args["omega"])
    except ValueError as e:
        raise Refused(str(e)) from e
    eng.stream_target(th, epoch, omega)
    return "stream " + str(np.round(np.broadcast_to(np.asarray(th, float), (6,)), 2).tolist())


def script_action(eng: Engine, action: str | None) -> str:
    """`script.pause` / `script.resume` on the crank-level rig: the run holds where it stands, or goes on."""
    if action not in ("pause", "resume"):
        raise Refused(f"script: no action {action!r} (pause or resume)")
    if not eng.run or eng.run.phase not in ("running", "pausing", "paused"):
        raise Refused("no run under way")
    eng.run.want = action == "resume"
    return action


def run(eng: Engine, action: str | None, args: dict, epoch: int) -> str:
    if action == "recover":
        recover.begin(eng)
        eng.installed(epoch)  # a recovery is a drive install: the Stop's freeze thaws through the choke (round 12 #146)
        return "recovering"
    raise Refused(f"no legs action {action!r}")


def crank_power(eng: Engine, action: str, leg: int | None = None, epoch: int | None = None) -> Tail | None:
    """A power verb on the crank-level rig: the one rule set (host/safety/powerrules.py, rig CRANK) on the View of this rig's machine
    (host/safety/powerview.py; the caller holds the engine's lock), then the engine's own enable / release / stop or the machine's reboot / clear.
    `epoch`: the Stop count the command was admitted under: an Enable admitted before a Stop that came since is refused under the lock, so it
    never reaches the G474 (#229). A stop returns its I/O (Engine.stop_state, #267): the caller runs it after the lock is released."""
    kind = "emu" if eng.machine.startswith("emu") else "real"
    if powerrules.check(action, powerview.crank(eng, eng.clock.now()), powerrules.Ctx(kind, CRANK, leg=leg)):
        return None  # (a release while off: already released, the one rule's answer)
    if action == "enable":
        eng.begin_enable(epoch)
    elif action == "release":
        return eng.release_state()  # the release's I/O: the caller runs it after the lock (run_after_lock, #274)
    elif action == "stop":
        return eng.stop_state("operator (page)")
    elif action == "reboot":
        eng.m.power("reboot", leg)
    elif action == "clear":
        eng.m.power("clear")
    return None
