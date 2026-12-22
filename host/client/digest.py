"""One digest of the machine for an agent: what `status`, `watch` and the end of every command say about the state it left, built from one frame.

A frame says everything (host/session/hostframe.py), in the wire's shape for the pages; an agent needs the few facts that answer "what is it doing,
may I drive, what do I do next" (and, in the emulated world, where the ball is: `ball`). The keys below are always there; the others only while they hold (a move under way, a script, a fault's
reason), so a quiet machine is a short line. Pure: a frame in, a dict out; the CLI prints it, the tests read it."""

from __future__ import annotations

import math
from typing import Any

from host.safety.boardstate import STATES  # (what each board state means and the way on: the page's words, one table)

BALL_REST_MM_S = (
    1.0  # mm/s across the plate: under it (and under BALL_REST_VZ_MM_S up or down) the ball counts as at rest
)
BALL_REST_VZ_MM_S = 5.0  # mm/s: the contact's jitter under a ball lying on a held plate reads up to 2.8 up and down (emulator, 2026-12-14; across 0.007), and 5 mm/s is a 1.3 µm hop
BALL_REST_HOLD_S = 0.5  # s (frame time) the ball must stay under BALL_REST_MM_S for `wait ball_at_rest`: a bounce's apex is slow for an instant
PARK_THEN = "after `after_s` s with the machine unused: moves to the park pose, then releases the drives"
POSE_DIGITS = 3  # mm and deg: the machine's own resolution is far coarser
SHOWN = (
    "move",
    "script",
    "stream",
    "limit",
    "recording",
    "park",
)  # the host block's keys an agent sees while they are not null


def busy_why(h: dict) -> str | None:
    """What motion is under way, in words: a script, a move, a stream still moving, or a balance trial (None: nothing moves; the mode alone stays
    after a motion has ended). `status` and `readiness` say this."""
    if script := h.get("script"):
        left = (
            f", {max(script['T'] - script['elapsed'], 0.0):.0f} s left" if "T" in script and "elapsed" in script else ""
        )
        return f"{script.get('label') or script.get('name') or 'a script'} is running{left}"
    if (h.get("recalibrate") or {}).get("running"):
        return "a recalibration is under way"
    if h.get("move"):
        return "a move is under way"
    if (h.get("stream") or {}).get("moving"):
        return "a stream is moving the plate"
    return "a balance trial is running" if h["mode"] == "balance" else None


def busy(h: dict) -> bool:
    """A motion is under way (busy_why says which)."""
    return busy_why(h) is not None


def _facts(h: dict) -> dict[str, Any]:
    """What the host block says while it holds: why it cannot drive, and what is under way."""
    out: dict[str, Any] = {}
    if h.get("lost"):
        out["lost"] = h["lost"]
    if h.get("unreachable"):
        out["unreachable"] = True
    if h.get("cancelled"):
        out["cancelled"] = h["cancelled"]
    for key in SHOWN:
        if h.get(key):
            out[key] = h[key]
    # the idle park waiting on a page's lease is no news (leasing.holder words it): the caller's own, or another's that `lease` already says. On a
    # hold of the bench it stays: that one refuses commands
    if str((out.get("park") or {}).get("waits_for", "")).startswith("page #"):
        del out["park"]
    if (park := out.get("park")) and "why_not" not in park:  # (a number of seconds alone does not say what they end in)
        out["park"] = {**park, "then": PARK_THEN}
    return {**out, **_zeros(h)}


def _zeros(h: dict) -> dict[str, Any]:
    """The doubt about the zeros with the way out of it, and the step of the recalibration under way."""
    out: dict[str, Any] = {}
    if (z := h.get("zeros") or {}).get("unverified"):
        out["zeros"] = z["reason"]
        if z.get("stage") and z.get("next"):
            out["recovery"] = {"stage": z["stage"], "next": z["next"]}
    if (job := h.get("recalibrate") or {}).get("running"):
        out["recalibrate"] = job["step"]
    return out


STOPPED = (
    "braked and holding where the plate stands: this hub recorded no stop (an earlier hub's, or one before it opened; a guard trip says `tripped` and why). "
    "`power enable` takes it again, `power release` lets the plate down"
)


def ball_at_rest(frame: dict) -> bool:
    """A ball is on the machine and neither rolls (BALL_REST_MM_S) nor bounces (BALL_REST_VZ_MM_S); False: none, or still moving."""
    ball = (frame.get("sim") or {}).get("ball") or {}
    if (vel := ball.get("vel")) is None:
        return False
    x, y, z = map(float, vel)
    return math.hypot(x, y) < BALL_REST_MM_S and abs(z) < BALL_REST_VZ_MM_S


class RestHold:
    """`wait ball_at_rest`'s predicate: the ball has been at rest (ball_at_rest) for BALL_REST_HOLD_S of frame time (the apex of a bounce is one slow frame, not rest),
    or no rest can come (`blocker`: no ball, or the world paused, so frame time stands still). `moving`: a frame saw it moving, so `since` is when it came to rest;
    False: it was already at rest when the wait began and `since` is the first frame it looked at (it came to rest at or before it)."""

    def __init__(self) -> None:
        self.since: float | None = None
        self.moving = False
        self.blocker: tuple[str, str] | None = None

    def __call__(self, frame: dict) -> bool:
        self.blocker = rest_blocker(frame)
        if self.blocker:
            return True
        if not ball_at_rest(frame):
            self.since, self.moving = None, True
            return False
        t = float(frame["t"])
        self.since = t if self.since is None else self.since
        return t - self.since >= BALL_REST_HOLD_S


def rest_blocker(frame: dict) -> tuple[str, str] | None:
    """Why a rest cannot come, as (error code, words): there is no ball (it left, or none was placed), or the world is paused (frame time stands still)."""
    if gone := ball_left(frame):
        return (
            "no_ball",
            f"there is no ball to rest: it left the world {gone['ago_s']:g} s before the last frame ({gone['why']}); `sim place` puts one back",
        )
    if not ((frame.get("sim") or {}).get("ball") or {}).get("pos"):
        return "no_ball", "there is no ball on the machine: `sim place` puts one"
    if frame.get("paused"):
        return (
            "paused",
            "the world is paused: frame time stands still, so a rest cannot be timed (`sim pause` resumes it)",
        )
    return None


def ball_motion(frame: dict) -> str | None:
    """The ball's speed beside what rest asks of it (None: no ball, or no velocity)."""
    ball = (frame.get("sim") or {}).get("ball") or {}
    if (vel := ball.get("vel")) is None:
        return None
    x, y, z = map(float, vel)
    return f"{math.hypot(x, y, z):.1f} mm/s: {math.hypot(x, y):.1f} across, {abs(z):.1f} up/down; at rest: under {BALL_REST_MM_S:g} and {BALL_REST_VZ_MM_S:g}"


def ball_left(frame: dict) -> dict | None:
    """The ball's departure ({ago_s, at, why}) while there is no ball on the machine, else None."""
    sim = frame.get("sim") or {}
    return None if (sim.get("ball") or {}).get("pos") else sim.get("gone")


def way_out(frame: dict, me: int | None = None, mine: str | None = None) -> str | None:
    """Who else holds the lease now, what it runs and the way past it; None while nobody else does. status, watch, every command's state and a
    refused claim all say these words (the frame's lease block, host/session/leasing.py lease_frame; ttl 0: lapsed, any claim takes it). `mine`: the
    name this client claims under (Client.who: its session's), so the line says whose the holder is; None, or a holder with no name: it cannot tell."""
    lease = frame.get("lease") or {}
    if (page := lease.get("holder")) in (None, me) or not lease.get("ttl"):
        return None
    name = lease.get("who")
    h = frame["host"]
    what = busy_why(h)
    if script := h.get(
        "script"
    ):  # (the stop is every page's, and says what it costs: cold agents waited 2 minutes not knowing they might, #1156)
        if "elapsed" in script:  # (negative: the plate is on its way home first)
            at = script["elapsed"]
            what = f"{what}, started {at:.0f} s ago" if at >= 0 else f"{what}, going home first"
        stop = "`stop-script` (any page may send it; the plate brakes and holds, the rest of that script is not run)"
    else:
        stop = "`power stop` (any page may send it; what that page drives brakes and holds)"
    # (three relay agents saw the holder's id in their own paths and still could not tell whether it was theirs: the line says it, #1156)
    if mine is not None and name == mine:
        head, past = (
            f"holder: your own client (page #{page}, started by an earlier command of yours)",
            f"it is yours: {stop} ends it, or `wait idle`",
        )
    elif mine is not None and name:
        head, past = (
            f"holder: another client (page #{page}, `{name}`)",
            f"wait for it (`wait idle`); {stop}, and that ends their run",
        )
    else:
        who = f", `{name}`" if name else ""
        own = "an earlier command of yours that still runs is such a page"
        head = f"another page (#{page}{who}) holds the lease until that command ends or its page closes ({own})"
        past = f"wait for it (`wait idle`), or {stop}"
    idle = f"it drives nothing now, and its lease lapses in {lease['ttl']:g} s unless renewed (a command of yours waits that out)"
    return f"{head}: {f'{what}; {past}' if what else idle}"


def _around(frame: dict) -> dict[str, Any]:
    """What is around the machine: where the emulated world's ball is (`sim place`/`drop`/`flick` say where, not a 5 KB frame)."""
    out: dict[str, Any] = {}
    sim = frame.get("sim") or {}
    if pos := (sim.get("ball") or {}).get("pos"):
        out["ball"] = [
            round(float(x), 1) for x in pos
        ]  # world mm: x, y are the plate's mm while it is level, z is the ball's centre height
        if (vel := sim["ball"].get("vel")) is not None:
            out["ball_mm_s"] = round(math.hypot(*map(float, vel)), 1)
            out["ball_at_rest"] = ball_at_rest(frame)
    elif sim.get("gone"):
        out["ball_gone"] = sim[
            "gone"
        ]  # {ago_s, at, why}: the ball is not in the world, and how long ago, where and why it left
    if (board := frame.get("board") or {}).get("state") in (
        "stopped",
        "tripped",
    ):  # (the drives are braked, not off: what that is and the way on)
        stopped = board["state"] == "stopped"
        why = board.get("why") or (
            STOPPED if stopped else f"{STATES['tripped']['means']}; next: {STATES['tripped']['next']}"
        )
        out["stopped"] = {
            "cause": board.get("cause", "unknown") if stopped else "trip",
            "why": why,
        }  # (cause: agent, playground, host, trip)
    return out


def _board(frame: dict) -> dict[str, Any]:
    """The machine's one state (host/safety/boardstate.py STATES: the page words the same names, web/control/gate/boardstate.js), what it means while
    it stands in the way, and the connection's or the drives' own reason. On and running are said although a hold refuses motion: `held` says that."""
    board = frame.get("board") or {}
    state = str(board.get("state"))
    if (row := STATES.get(state)) is None:
        return {}
    out: dict[str, Any] = {"state": state}
    if row["layer"] != "ready":
        out["means"] = row["means"]
    if row["layer"] in ("host", "connection", "drives") and board.get("why"):
        out["state_why"] = board["why"]
    return out


def _tilt(frame: dict) -> dict | None:
    """The IMU tilt watch's finding while it is not ok: the plate IMU's tilt against the encoders' FK (host/calrun/tiltwatch.py)."""
    w = (frame.get("cal") or {}).get("tilt") or {}
    if w.get("status", "ok") == "ok":
        return None
    said = (
        ("status", w["status"]),
        ("residual_deg", (w.get("last") or {}).get("residual_deg")),
        ("next", w.get("next")),
    )
    return {k: v for k, v in said if v is not None}


def _gyro(frame: dict) -> str | None:
    """The moving-gyro alarm's state while the machine is driven: `watching`, or `blind: <why>` (the daemon's alarm, host/rtclient/protocol.py
    `GYRO_STATES`): a blind alarm catches nothing, so an agent reads it here, not only in the raw telemetry field. None: not driven or not known."""
    state = (frame["host"].get("link") or {}).get("gyro_state")
    return state if isinstance(state, str) and state not in ("idle",) else None


def _reference(hello: dict) -> dict[str, Any]:
    """What `pose` is read against, from hello: `home` (pose 0 is the CAD origin; `move --target home` goes there, so a cold agent sees where home
    is) and `level`, the [roll, pitch] that is level to gravity (pose angles are the base's; omitted while any `rp` is None, with `level_why`
    when a stored one is not applied or cannot be read)."""
    out: dict[str, Any] = {}
    if (home := hello.get("home")) is not None:
        out["home"] = [round(float(x), POSE_DIGITS) for x in home]
    if level := hello.get("level"):
        if all(x is not None for x in level["rp"]):
            out["level"] = [round(float(x), POSE_DIGITS) for x in level["rp"]]
        if level.get("why"):
            out["level_why"] = level["why"]
    return out


def digest(frame: dict, hello: dict | None = None, me: int | None = None, mine: str | None = None) -> dict:
    """The agent's view of `frame`: t, the machine's state, power (state, drives only when they are not all alike, fault, next), mode, pose, driver; and what is under way.

    `hello`: the hub's, for what the pose is read against (_reference)."""
    h, p = frame["host"], frame["host"]["power"]
    drives = list(p["drives"])
    out: dict[str, Any] = {
        "t": round(float(frame["t"]), 3),
        **_board(frame),
        "power": p["state"],
        "mode": h["mode"],
        "busy": busy(h),
        "pose": [round(float(x), POSE_DIGITS) for x in h["pose"]],
        "driver": frame.get("driver"),
    }
    if why := busy_why(h):
        out["busy_why"] = why
    out.update(_reference(hello or {}))
    if len(set(drives)) > 1:  # (six alike say nothing the state does not)
        out["drives"] = drives
    if (
        p.get("motor") is not None
    ):  # (the drives' supply switch as the G474 last said it; absent: a firmware without one)
        out["motor"] = p["motor"]
    out["fault"] = p["fault"]
    out["next"] = list(
        p.get("next", [])
    )  # the power verbs that take now, in the order back to `on` (host/safety/powerrules.py next_steps)
    if p.get("waiting"):
        out["waiting"] = p[
            "waiting"
        ]  # why the drives are not back and each leg's state (host/served/realturn.py waiting_view); its commands are in `next`
    if p.get("held"):
        out["held"] = p["held"]
    out.update(_facts(h))
    if tilt := _tilt(frame):
        out["tilt"] = tilt
    if gyro := _gyro(frame):
        out["gyro"] = gyro
    out.update(_around(frame))
    if lease := way_out(frame, me, mine):
        out["lease"] = lease
    return out
