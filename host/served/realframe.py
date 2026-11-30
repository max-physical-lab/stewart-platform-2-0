"""The real (or emulated) machine's hello and frame on the pages' wire (hwc/1; host/hostframe.py builds the envelope).

The same `host` block as the simulated session's (host/hostframe.py), without what only a simulation has: no `sim`, no ball, no
camera. Hello and the frame envelope come from hostframe (hello_of, envelope): one builder for both sessions. The pages draw `q` at
`base.pose`; the host solves `q` (host/hostframe.py Drawn) at the pose the encoders say. What the real machine adds: `host.link` (the link's
counters), `host.tick` (the host's own tick lateness: host/served/realrun.py jitter), `host.failed`, and `driver` (the page that holds the lease)."""

from __future__ import annotations

import time

import numpy as np

from control.balancer import ControlSpec
from plant.drop import SETTLE_MM

from .. import emutime, emuworld, leasing, modereg, robotjson
from ..safety import modegate
from ..shadow import plantver
from ..host import Hold
from .realmove import Go
from .realstream import Stream
from ..scriptrun import ScriptRun
from ..buildid import BUILD

FRAME_HZ = 30  # frames a second (the simulated session's are 60: the real host's tick must not wait on the GIL for them)


def mode_of(s) -> str:
    """The mode the frame says: a running Go, ScriptRun or Stream is move, script or stream; any other running mode is the one the session
    started (Balance: host/served/realmodes.py); a Hold keeps the label the last one left (D9: a finished move is still Move), the session's own
    `hold` is idle (its rename: P1.4b). (Every mode not a Go was once called a script: a Stream showed the page Script, 11-30.)"""
    m = s.host.mode
    if isinstance(m, Hold):
        return {"hold": "idle"}.get(s.mode, s.mode) if s.mode in ("hold", *modegate.RUNS) else "idle"
    for kind, label in ((Go, "move"), (ScriptRun, "script"), (Stream, "stream")):
        if isinstance(m, kind):
            return label
    return s.mode


def hello(live) -> dict:
    """hwc/1's required keys and this machine's own; `sim` on the emulated machine."""
    from .. import hostframe  # the platform's frame math: loaded where it is used, see realbuild.build

    plant, safety = live.session.ready()
    spec = ControlSpec()
    try:
        cap = spec.tilt_max if plant.tilt_cap is None else plant.tilt_cap
    except RuntimeError:  # no certified Balance cone in motion_space.json yet (npm run space unfinished): no tilt is offered to Balance; moves are unaffected
        cap = 0.0
    return hostframe.hello_of(hostframe.HelloView(
        robot=robotjson.robot_of(live.rig), frame_hz=FRAME_HZ, ctrl_hz=live.session.runner.rate, mode=mode_of(live.session),
        modes=modereg.hello_modes(), readiness=modegate.report(live), scene=robotjson.SCENE, power=live.session.status().state,
        **emutime.state(live.session.clock), build=BUILD, kind=live.spec.kind, rig=getattr(live, "rig_kind", "platform"), spec=str(live.spec),
        device=live.spec.device, shadow=_shadow_hello(live),
        calibrated=plantver.hello(None if getattr(live, "shadow", None) is None else live.shadow.fit),
        ratio=live.ratio, home=plant.home.tolist(), safety=safety,
        balance={"target": list(spec.target), "settle": SETTLE_MM, "tiltMax": min(spec.tilt_max, cap)}, scripts=live.scripts,
        extra=_sim_hello(live, plant, min(spec.tilt_max, cap))))


def _sim_hello(live, plant, tilt_max: float) -> dict:
    """hello.sim on the emulated machine (host/emuworld.py hello); none on a real one."""
    sim = emuworld.hello(live, live.session.runner.rate, plant.plate_top, tilt_max)
    return {} if sim is None else {"sim": sim}


def frame(live) -> dict:
    """The frame now. The host's state is read under the tick's lock (a copy); the joints are solved after it, off the tick."""
    from .. import hostframe  # see hello

    s = live.session
    plant = s.ready()[0]
    h, run = s.host, s.runner
    with run.lock:
        st = s.machine.status()
        blk = hostframe.block(h, st)
        can = hostframe.can(h, s.machine, live.spec.kind, getattr(live, "rig_kind", "platform"), run.failed)  # (under the tick's lock)
        t, mode, link, failed = run.clock.now(), mode_of(s), dict(s.machine.stats), run.failed
        time_ = emutime.state(run.clock)  # (an emulator's pause and timescale; a real machine's: never paused, k 1)
        lost = getattr(s.machine, "lost", None)  # (host/served/realmachine.py: why the link is down, None while it is up)
        script = h.mode.state(h.t) if isinstance(h.mode, ScriptRun) else None
        move = h.mode.state(h.t) if isinstance(h.mode, Go) else None
    d = hostframe.drawn(plant)
    tj = d.target(blk["setpoint"])
    drawn = blk["pose"]
    if blk["lost"] and blk["q"] is not None:  # no pose: draw the nearest one the encoders' angles close on, not the stale pose
        near = h.nearest_pose(np.asarray(blk["q"], float))
        drawn = near.tolist() if near is not None else drawn
    j = d.target(drawn)
    if j is not None:
        live.joints = j  # an unsolvable pose (past the reach): the pages keep the last
    elif live.joints is None:
        live.joints = d.target([0, 0, 0, 0, 0, 0]) or []
    j = live.joints or []
    return hostframe.envelope(
        t=round(t, 4), w=time.perf_counter(), q=[x for leg in j for x in leg], pose=drawn, mode=mode, **time_, rt=emuworld.rt(live, time_["k"]),
        driver=leasing.driver(live), lease=leasing.lease_frame(live), power_can=can,
        machine=machine(live.spec, lost, absent=live.absent), shadow=_shadow_block(live),
        host={"t": t, "mode": mode, **blk, "target": blk["setpoint"], "targetJoints": tj,
              **hostframe.no_mode(script=script, move=move, certifying=_planning(live), **_walk(live)), "link": _finite(link), "tick": run.jitter(), "failed": failed,
              "late_frames": live.late_frames},
        **({"legs": live.crank.snap} if live.crank is not None else {}),
        **({"sim": sim} if (sim := emuworld.sim_block(live, time_)) is not None else {}),
        **({"cal": {"skip": live.skip.snapshot()}} if getattr(live, "skip", None) is not None else {}))


def _shadow_hello(live) -> dict | None:
    feed = getattr(live, "shadow", None)  # (host/shadow/feed.py ShadowFeed; None: no shadow in this session)
    return None if feed is None else feed.hello()


def _shadow_block(live) -> dict | None:
    feed = getattr(live, "shadow", None)
    return None if feed is None else feed.block()


def machine(spec, lost: str | None, absent: bool = False) -> dict:
    """frame `machine` (13 §A7, the playground's pill): {kind, link: connected | link_down | no_device, why, device, sn}. `sn`: the spec's serial
    (real:sn:). `absent`: no device behind the session yet (host/absent.py); its `why` is the retry's last word."""
    if absent:
        return {"kind": spec.kind, "link": "no_device", "why": lost, "device": None, "sn": spec.serial}
    return {"kind": spec.kind, "link": "connected" if lost is None else "link_down", "why": lost, "device": spec.device, "sn": spec.serial}


def _finite(d: dict) -> dict:
    """The link's counters for JSON: a NaN (none yet) is null."""
    return {k: (None if isinstance(v, float) and not np.isfinite(v) else v) for k, v in d.items()}


def _planning(live) -> dict | None:
    """A Go being certified and planned (host/served/realmove.py): the simulation's `certifying` (what, its stage and percent)."""
    w = live.planning
    return None if w is None else w.state()


def _walk(live) -> dict:
    """The stream's `limit` (why its last walk stopped short) and `walking` (a target not handed on yet): the simulation's frame keys, from the
    served machine's wall (host/served/realwall.py); none on a rig without one."""
    w = live.wall
    return {} if w is None else {"limit": w.limit, "walking": w.walking}
