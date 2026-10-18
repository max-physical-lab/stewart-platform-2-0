"""The live session's commands (host/live.py; the protocol: host/report.py),
applied on the session thread: each is refused (ValueError, answered to its
page) with nothing changed, or done. Go, a Script run and the ways into
Stream and Balance are certified first (Live._certified: a way out of a rest
outside the motion space possibly off the thread, host/certify.py). Split
from live.py for length: it uses Live's private state on purpose."""

from __future__ import annotations

from .host import Hold
from .motion import as_pose
from .plan import plan_path
from .scripts import SCRIPTS, ScriptRun
from . import world


def apply(live, msg: dict, page=None) -> None:
    if not isinstance(msg, dict):
        raise ValueError(f"a command is a JSON object, not {type(msg).__name__}")
    kind, h = msg["type"], live.host
    if kind == "mode":
        live._set_mode(msg["mode"], page)
    elif kind == "stream":
        if live.mode != "stream":
            raise ValueError("stream: switch to Stream first")
        if live.entering is not None:  # on the way into the space: the latest target waits
            live.held, live.target_by = as_pose(msg["pose"]), page
            return
        if live.motion.plan is not None:  # a move still running under the stream: certified from where it is
            live.safety.start(h.setpoint)
        live.motion.stream(live.safety.stream(as_pose(msg["pose"])))  # as far as the space lets it
        live.target_by = page
    elif kind == "move":
        if live.mode != "move":
            raise ValueError("Go: switch to Move first")
        speed = float(msg["speed"])
        if not 0 < speed <= 1:
            raise ValueError(f"speed {msg['speed']!r}: want 0 < speed ≤ 1 (of the fastest move)")
        target = as_pose(msg["target"])
        if live.motion.plan is not None or live.motion.filter.moving():
            raise ValueError("still moving: Go again once it has settled")
        live._certified(page, "move", {"move": target.tolist()}, target, lambda pts: go(live, page, pts, speed))
    elif kind == "script":
        if live.mode != "script":
            raise ValueError("Run: switch to Script first")
        name = msg["name"]
        if name not in SCRIPTS:
            raise ValueError(f"script {name!r}: one of {list(SCRIPTS)}")
        live._certified(page, "script", {"script": name}, live.plant.home, lambda pts: script(live, name, pts))
    elif kind == "stopScript":
        if not isinstance(h.mode, ScriptRun):
            raise ValueError("Stop: no script is running")
        live.plant.wrench[:] = 0
        h.mode = Hold(h.setpoint)
    elif kind == "power":
        if msg.get("action") == "enable" and h.lost:
            raise ValueError(f"not while the pose is unknown: {h.lost}")
        live.runner.machine.power(msg["action"])
    elif kind == "sim":
        live._sim(msg)
    else:
        raise ValueError(f"unknown command {kind!r}")


def go(live, page, points, speed: float) -> None:
    """Go, certified (`points`: start, a way out's waypoints, target): the move planned from
    the host's setpoint, its first tick the next."""
    plan = live.motion.move(live.host.setpoint, points[-1], speed, live.runner.next, via=points[1:-1])
    live.target_by = page
    live.emit({"type": "planned", "to": page, "T": plan.T, "Tmin": plan.Tmin, "binding": plan.binding})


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
    try:
        apply(live, msg, page)
    except (ValueError, KeyError, TypeError) as e:
        live.emit({"type": "refused", "to": page, "re": re, "message": f"{e}"})
    except Exception as e:  # noqa: BLE001 — refused, reported; the session goes on
        live.emit({"type": "refused", "to": page, "re": re, "message": f"failed: {type(e).__name__}: {e}"})
