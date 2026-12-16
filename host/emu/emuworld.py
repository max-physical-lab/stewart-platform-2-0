"""The emulated machine's world: the hand's ball actions (sim.place, drop, throw, flick, push, remove) go to the emulator's process,
where host/world/world.py ball acts on its plant (host/emu/camwire.py, the wire its runner for a push's end). A throw's preview
(sim.preview) is answered by the same process, to the asking page. The ball is the camera's world: an emulator launched without its
camera (--camera emu) refuses them. A drop or throw is told to every page ({type: throw}), timed in link seconds. The disturbances
(sim.disturb, stream) are host/world/disturb.py's Disturber on the emulator's plant (host/emu/worldwire.py). hello.sim and the
frame's `sim` say what only a simulation has."""

from __future__ import annotations

from control.balancer import ControlSpec
from hw.drop import judge_table
from host.base.policyhooks import Policed, Targets
from host.emu import emutime
from host.link.linkio import MAX_K
from hw.ball import BALLS
from hw.ballsample import resolve
from hw.drop import DROP, DROP_V

KEEP_UP = 0.95  # rt under this share of k is behind
PASSED = (
    "type",
    "action",
    "id",
    "ask",
)  # the command's own (`ask`: the sequence the page stamped, cmd.run); the rest is the hand's (xy, height, v, roll …), as world.ball reads them


def ball(live, page, msg: dict) -> None:
    emu = live.session.emulator
    if emu is None:
        raise ValueError("no emulator in this session")
    info = emu.ball(msg["action"], **{k: v for k, v in msg.items() if k not in PASSED})  # ValueError: refused
    if info is not None:
        live.throws += 1
        live.throw = {"id": live.throws, "t": live.session.clock.now(), "kind": emu.ball_kind, **info}
        live._out({"type": "throw", "throw": live.throw})


def preview(live, page, msg: dict) -> None:
    """sim.preview: a throw's release and predicted flight on the emulator's world (host/world/world.py preview), told to the asking page
    only; nothing is thrown."""
    emu = live.session.emulator
    if emu is None:
        raise ValueError("no emulator in this session")
    info = emu.ball("preview", **{k: v for k, v in msg.items() if k not in PASSED})
    live._out({"type": "preview", "to": page, "throw": info})


def disturb(live, page, msg: dict) -> None:
    """sim.disturb, stream: on the emulator's plant (host/emu/worldwire.py: host/world/disturb.py's Disturber), with Balance's
    settle band while Balance runs (a response has settled when the ball has); ValueError: refused."""
    emu = live.session.emulator
    if emu is None:
        raise ValueError("no emulator in this session")
    # the running Balance's target (host/served/realtarget.py; set_target swaps the array whole, so no lock)
    mode = live.session.host.mode
    policy = mode.policy if isinstance(mode, Policed) else None
    r = policy.r if isinstance(policy, Targets) else ControlSpec().target
    band = (
        [[float(r[0]), float(r[1])], judge_table()["settle"]]
        if msg["action"] == "disturb" and live.session.mode == "balance"
        else None
    )
    emu.disturb(
        {**msg, **({"band": band} if band is not None else {})}
    )  # (the page's message as the Disturber takes it)


def _world(live) -> dict | None:
    emu = live.session.emulator
    return None if emu is None else emu.world


def rt(live, k: float) -> float:
    """The frame's rt (link s per wall s, as it ran) from the emulator's latest world report (host/emu/emulator.py
    Emulator.pace); a machine without one runs at its k (a real G474: 1)."""
    return k if (w := _world(live)) is None else w["rt"]


def hello(live, rate: float, plate_top: float, tilt_max: float) -> dict | None:
    """hello.sim: what only a simulation has, as the page's tools read it (the pitcher, the disturbances, pause and the timescale): the
    balls and this one, the plate's top, the timescale and its ceiling, the hand, the drops Balance is verified for, the disturbances'
    kinds and caps (host/world/disturb.py hello), the launch table and envelopes (host/world/pitch.py launch_table). None: no emulator (a real machine)."""
    emu = live.session.emulator
    if emu is None:
        return None

    from host.world import disturb  # lazy: defers coal/numba/scipy
    from host.world.pitch import launch_table  # lazy: keeps host.server startup unchanged
    from host.world.world import FLICK, PUSH_S  # lazy: defers coal/numba/scipy

    t = emutime.state(live.session.clock)
    return {
        "balls": list(BALLS),
        "kind": emu.ball_kind,
        "plateTop": plate_top,
        "k": t["k"],
        "paused": t["paused"],
        "throw": live.throw,
        "hand": {"flick": FLICK, "pushS": PUSH_S},
        "kMax": MAX_K,
        "drop": {"r_mm": DROP["r"], "height_mm": list(DROP["height"]), "v_max_mm_s": DROP_V},
        "launch": launch_table(),
        "disturb": disturb.hello(rate, resolve(emu.ball_kind), tilt_max),
    }


def gone_block(w: dict) -> dict | None:
    """The ball's departure as the frame tells it: how long before the report (`ago_s`: the plant's clock is not the frame's `t`, an age is the
    same on both), where (world mm) and why; None while it is in play."""
    g = w.get("gone")
    return None if g is None else {"ago_s": round(max(0.0, w["t"] - g["t"]), 3), "at": g["at"], "why": g["why"]}


def sim_block(live, time_: dict) -> dict | None:
    """The frame's `sim` from the emulator's latest world report (EMU_WORLD): rtMax, how fast it could run here
    (its serving loop's flat-out pace), and behind (rt under KEEP_UP of k, unpaused) beside the world; None: no emulator or no report yet."""
    if (w := _world(live)) is None:
        return None
    return {
        "ball": w["ball"],
        "gone": gone_block(w),
        "kind": live.session.emulator.ball_kind,
        "throw": live.throw and live.throw["id"],
        "radius": w["radius"],
        "load": w["load"],
        "disturb": w["disturb"],
        "rtMax": w["rtMax"],
        "behind": not time_["paused"] and w["rt"] < KEEP_UP * time_["k"],
    }
