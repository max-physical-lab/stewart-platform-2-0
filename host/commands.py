"""The live session's commands (host/live.py; the protocol: host/report.py),
applied on the session thread: each is refused (ValueError, answered to its
page) with nothing changed, or done. Go, a Script run and the ways into
Stream and Balance are certified first (Live._certified: a way out of a rest
outside the motion space possibly off the thread, host/certify.py). Split
from live.py for length: it uses Live's private state on purpose."""

from __future__ import annotations

import copy
import math

import numpy as np

from .host import Hold
from .motion import as_pose
from .plan import plan_path
from .scripts import SCRIPTS, ScriptRun
from . import disturb, modegate, powerrules, powerview, rallylive, returner, world


def apply(live, msg: dict, page=None) -> None:
    if not isinstance(msg, dict):
        raise ValueError(f"a command is a JSON object, not {type(msg).__name__}")
    kind, h = msg["type"], live.host
    if kind == "mode":
        live._set_mode(msg["mode"], page)
    elif kind == "stream":
        if live.mode != "stream":
            raise ValueError("stream: switch to Stream first")
        if live.entering is None and live.motion.plan is not None:  # a move running under the stream: to its end
            live.entering = live.motion.plan.end
        if live.entering is not None:  # on the way (into the space, or a move's): the latest target waits (_power)
            live.held, live.target_by = as_pose(msg["pose"]), page
            return
        if not live.safety.anchored:  # a refused start or a dead gate since: anew where the host rests
            live.safety.start(rest(live))
        streamed(live, live.safety.stream(as_pose(msg["pose"])))  # as far as the space lets it (maybe later)
        live.target_by = page
    elif kind == "move":  # modeless (04 P1.4): a Go from another mode enters Move first (at once: not homing); a dry one plans only
        speed = float(msg["speed"])
        if not 0 < speed <= 1:
            raise ValueError(f"speed {msg['speed']!r}: want 0 < speed ≤ 1 (of the fastest move)")
        target = as_pose(msg["target"])
        if msg.get("dry") is True:
            live._certified(page, "move", {"move": target.tolist(), "dry": True}, target, lambda pts: planned(live, page, pts, speed))
            return
        if live.mode != "move":
            live._set_mode("move", page)
        if live.motion.plan is not None or live.motion.filter.moving():
            raise ValueError("still moving: Go again once it has settled")
        live._certified(page, "move", {"move": target.tolist(), "mode": "move"}, target, lambda pts: go(live, page, pts, speed))
    elif kind == "script":  # modeless, as a move
        name = msg["name"]
        if name not in SCRIPTS:
            raise ValueError(f"script {name!r}: one of {list(SCRIPTS)}")
        if live.mode != "script":
            live._set_mode("script", page)
        live._certified(page, "script", {"script": name}, live.plant.home, lambda pts: script(live, name, pts))
    elif kind == "stopScript":
        if not isinstance(h.mode, ScriptRun):
            raise ValueError("Stop: no script is running")
        live.plant.wrench[:] = 0
        h.mode = Hold(h.setpoint)
    elif kind == "readiness":  # every page's, paused too (host/modegate.py; the sim runs every mode)
        live.emit({"type": "readiness", "to": page, **modegate.report(live)})
    elif kind == "ranges":  # the sliders' feasible intervals at a pose (host/wallgate.py): to this page, later
        box = msg.get("box")  # [lo, hi]: the sliders' tracks, no walk past them
        live.safety.wall.ranges(page, as_pose(msg["pose"]), None if box is None else [as_pose(box[0]), as_pose(box[1])])
    elif kind == "return":  # Return's target (host/returner.py): kept for the mode, at once if in force
        aim(live, msg)
    elif kind == "rally":  # Rally's wall (host/rallylive.py): kept for the mode, in force at once if it is on
        rallylive.configure(live, msg, page)
    elif kind == "power":  # the one rule set (host/powerrules.py): the sim refuses what the real machine's host refuses
        act, m = str(msg.get("action")), live.runner.machine
        powerrules.check(act, powerview.view(h, m, failed=getattr(live.runner, "failed", None)),
                         powerrules.Ctx("sim", force=msg.get("force") is True, leg=msg.get("leg")))
        m.power(act)
    elif kind == "cal":  # the calibration reads (12 §3.5): the same file, the simulation answers them too (free)
        from host import calverbs  # noqa: PLC0415
        live.emit({"type": "cal", "action": msg.get("action"), "to": page, "id": msg.get("id"), "ok": True, "data": calverbs._json(calverbs.read(msg))})
    elif kind == "sim" and msg.get("action") in disturb.ACTIONS:  # the world's (host/disturb.py)
        disturb.command(live, msg)
    elif kind == "sim":
        sim(live, msg, page)
    else:
        raise ValueError(f"unknown command {kind!r}")


AIM_RANGE = {"distance": (0.0, 5000.0), "azimuth": (-360.0, 360.0), "height": (-300.0, 3000.0)}


def aim(live, msg: dict) -> None:
    """{type: return, distance?, azimuth?, height?} (mm, deg, mm): Return's target."""
    new = dict(live.return_aim)
    for k, (lo, hi) in AIM_RANGE.items():
        if k in msg:
            x = msg[k]
            if not isinstance(x, (int, float)) or isinstance(x, bool) or not (math.isfinite(x) and lo <= x <= hi):
                raise ValueError(f"return: {k} {x!r}: a number in [{lo:g}, {hi:g}]")
            new[k] = float(x)
    live.return_aim = new
    if isinstance(m := live.host.mode, returner.Return):
        m.set_target(returner.target_of(live.sensor.cam, float(live.plant.home[2]), new["distance"], new["azimuth"],
                                        new["height"]))


def sim(live, msg: dict, page=None) -> None:
    """A simulated-world action (host/report.py): the world's hand (host/world.py), the timescale,
    a new ball or a power-cycled machine."""
    p, act = live.plant, msg["action"]
    if act == "preview":  # a throw's predicted flight, to the asking page; nothing changes
        live.emit({"type": "preview", "to": page, "throw": world.preview(p, msg)})
    elif act == "timescale":
        k = float(msg["k"])
        if not (math.isfinite(k) and 0 < k <= live.max_k):
            raise ValueError(f"timescale {msg['k']!r}: want 0 < k ≤ {live.max_k}")
        live.k = live.rt = k  # rt: until frames say otherwise, keeping up
        live.rt_sim = live.rt_wall = live.rt_adv = live.rt_over = live.rt_chunks = 0  # a window at one k
    elif act in ("reset", "kind"):  # a new ball, the machine as it was; reset: power-cycled
        on = act == "kind" and live.host.power == "on"
        rebuild(live, msg["kind"] if act == "kind" else live.ball, on, live.mode if on else "idle")
    elif (info := world.ball(p, live.runner, live.rng, act, msg)) is not None:
        if (expect := getattr(live.host.mode, "expect", None)) is not None:  # Return: the launch, before it is seen
            info["early"] = expect(np.asarray(info["p"], float), np.asarray(info["v"], float), live.host.t)
        live.throws += 1
        live.throw = {"id": live.throws, "t": p.t, "kind": live.ball, **info}
        live.emit({"type": "throw", "throw": live.throw})


def rebuild(live, ball: str, powered: bool, mode: str) -> None:
    """A new machine (Live._machine) in `mode`; all or nothing: if the mode fails on it, the old
    machine is the session's again, whole (all _build sets, the motion models' plan and filter, the
    random stream, the motion space's Safety and the certifier's worker on it)."""
    if mode == "rally" and ball != rallylive.BALL:  # (rallylive.of would name entering it: the ball is what is being changed here)
        raise ValueError(f"rally: the {ball} ball is not the rally's (planned for the {rallylive.BALL}): leave Rally first")
    drawn, m = live.rng.bit_generator.state, live.motion
    new = live._machine(ball, powered)
    was = {k: getattr(live, k) for k in new}, m.plan, copy.copy(m.filter)  # reset() rebinds its arrays
    old = live._commit(new)
    try:
        live._set_mode(mode)
    except Exception:
        if old is not None:  # a new motion space's Safety: dropped, the old one back
            live.safety.close()
        live.__dict__.update(was[0])
        m.plan, m.filter = was[1], was[2]
        live.rng.bit_generator.state = drawn
        live.certifier.prepare(live.plant.signature)
        raise
    if old is not None:
        old.close()


def power(live) -> None:
    """The mode follows the machine's power: none while it is not on, and after it comes on the
    host holds where it stands (host/host.py); a stream's way into the space, arrived: its start."""
    h = live.host
    if h.resynced != live.resynced or (h.power != "on" and live.mode != "idle"):
        live.resynced = h.resynced
        live.certifier.cancel("the machine's power")  # it holds no more where the way out starts
        if live.mode != "idle":
            live.plant.wrench[:] = 0
            live.mode, live.target_by, live.entering, live.held = "idle", None, None, None
            rallylive.wall(live, "idle")  # (the world's wall goes with the mode)
            if h.power != "on":
                h.mode = Hold(h.setpoint)
    if live.entering is not None and live.motion.plan is None:  # a stream's way in has arrived
        try:
            live.safety.start(h.setpoint)
        except (ValueError, RuntimeError) as e:  # refused where it arrived: hold there, no rebuild
            live.mode, live.target_by, h.mode = "idle", None, Hold(h.setpoint)
            live.emit({"type": "error", "message": f"stream: {e}"})
        else:
            pose = None if live.held is None else live.safety.stream(live.held)
            if pose is not None:  # else it comes back through the gate (walked)
                live.motion.stream(pose)
        live.entering = live.held = None


def rest(live):
    """Where the host comes to rest: the stream filter's target (a certified pose: the last
    one streamed, a move's end) while it streams or moves, else its setpoint."""
    h = live.host
    return live.motion.target() if h.mode is live.motion else h.setpoint


def streamed(live, pose) -> None:
    """A certified stream pose (None: not back yet, host/wallgate.py) to the host, while it streams."""
    if pose is not None and live.mode == "stream" and live.entering is None:
        live.motion.stream(pose)


def walked(live) -> None:
    """What the gate certified since the last chunk: the stream's pose, ranges to the
    page that asked, errors to every page."""
    streamed(live, live.safety.poll())
    if (why := live.motion.filter.take_refusal()) is not None:  # the stream stopped short of a gravity limit
        live.emit({"type": "error", "message": f"stream: {why}"})
    while live.safety.replies:
        msg = live.safety.replies.pop(0)
        if msg[0] == "ranges":
            live.emit({"type": "ranges", "to": msg[1], **msg[2]})
        elif msg[0] == "error":
            live.emit({"type": "error", "message": f"the wall ({msg[1]}): {msg[2]}"})


def go(live, page, points, speed: float) -> None:
    """Go, certified (`points`: start, a way out's waypoints, target): the move planned from
    the host's setpoint, its first tick the next."""
    plan = live.motion.move(live.host.setpoint, points[-1], speed, live.runner.next, via=points[1:-1])
    live.target_by = page
    live.emit({"type": "planned", "to": page, "T": plan.T, "Tmin": plan.Tmin, "binding": plan.binding})


def planned(live, page, points, speed: float) -> None:
    """A dry Go: the move certified and planned as `go` would, told to its page, nothing installed (host/motion.py plan_path)."""
    plan = plan_path(live.motion.planner, live.rate, [live.host.setpoint, *points[1:]], speed)
    live.emit({"type": "planned", "to": page, "T": plan.T, "Tmin": plan.Tmin, "binding": plan.binding, "dry": True})


def script(live, name: str, points) -> None:
    """A Script run, its way home certified (`points`): home, then the trajectory."""
    h = live.host
    home = plan_path(live.motion.planner, live.rate, [h.setpoint, *points[1:]], 0.5)
    live.plant.wrench[:] = 0  # a push of the script this one replaces ends with it
    run = h.mode = ScriptRun(name, home, live.runner.next)
    if run.script.push:
        world.script_push(live.runner, run, lambda: live.host.mode is run)


def run(live, page, msg) -> None:
    """One command; refused: answered to its page."""
    re = msg.get("type") if isinstance(msg, dict) else None
    act = {"action": msg.get("action")} if re == "sim" else {}  # which sim action it was (a card, a preview, a throw …: the page routes by it)
    try:
        apply(live, msg, page)
    except (ValueError, KeyError, TypeError) as e:
        live.emit({"type": "refused", "to": page, "re": re, **act, "message": f"{e}"})
    except Exception as e:  # refused, reported; the session goes on
        live.emit({"type": "refused", "to": page, "re": re, **act, "message": f"failed: {type(e).__name__}: {e}"})
