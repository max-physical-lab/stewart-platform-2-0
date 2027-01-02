"""The real (or emulated) machine's hello and frame on the pages' wire (hwc/1; host/session/hostframe.py builds the envelope).

The readiness document rides hello; its changes are pushed once a frame by host/served/readypush.py (a broadcast: no `to`).

The same `host` block as the simulated session's (host/session/hostframe.py), without what only a simulation has: no `sim`, no ball, no
camera. Hello and the frame envelope come from hostframe (hello_of, envelope): one builder for both sessions. The pages draw `q` at
`base.pose`; the host solves `q` (host/session/hostframe.py Drawn) at the pose the encoders say. What the real machine adds: `host.link` (the link's
counters), `host.tick` (the host's own tick lateness: hwc/serve/machine/runner.py jitter), `host.failed`, `host.moved` (how the last move ended, and `why` when something ended it: host/served/realhold.py `_verdict`), and `driver` (the page that holds the lease)."""

from __future__ import annotations

from hwc.serve.control import lease as leases
from host.base.rigdata import PLATFORM
import time

import numpy as np

from control.balancer import ControlSpec

from host.calrun import zerocheck
from host.safety import boardstate
from host.emu import emutime, emuworld
from hwc.motor import stopnote

from host.contract import modereg
from host.rules import robotjson
from host.session import modegate
from host.session.ready import unread
from host.machine.absent import AbsentMachine
from hwc.serve.machine.modes import at_rest
from hwc.serve.machine.modes import Hold
from host.session.modectx import level_said, tilt_cap
from host.session.modes import Balance
from hw.ball import BALLS, BENCH
from . import realroutines, realsessionrec, realturn
from .realmove import Go
from hwc.serve.machine.modes import Stream
from host.session.scriptrun import ScriptRun
from hwc.tape.jsonsafe import json_safe
from host.base.buildid import BUILD

FRAME_HZ = (
    30  # frames a second (the simulated session's are 60: the real host's tick must not wait on the GIL for them)
)


def mode_of(s) -> str:
    """The mode the frame says: the host's own mode's label (a Go says move, a ScriptRun script, a Stream stream, a Balance balance: host/session/
    host.py Mode.label); a Hold keeps the label the last one left (a finished move is still Move) when that names a run, else idle. (Every mode
    not a Go was once called a script: a Stream showed the page Script, 11-30; one label on the object, #843, cannot be out of step with it.)"""
    m = s.host.mode
    return m.label if not isinstance(m, Hold) or m.label in modereg.RUNS else "idle"


def hello(live) -> dict:
    """hwc/1's required keys and this machine's own; `sim` on the emulated machine."""
    from host.session import (
        hostframe,
    )  # the platform's frame math: loaded where it is used, see realbuild.build  # lazy: defers coal/mujoco/numba/scipy

    s, machine_spec = live.snapshot()
    plant, safety = s.ready()
    cap, _ = tilt_cap(
        plant
    )  # the certified cone; 0.0 without one yet: no tilt is offered to Balance; moves are unaffected
    ball_spec = BALLS.get(live.opening.ball, BALLS[BENCH])
    return hostframe.hello_of(
        hostframe.HelloView(
            robot=robotjson.robot_of(live.rig),
            frame_hz=FRAME_HZ,
            ctrl_hz=s.runner.rate,
            mode=mode_of(s),
            modes=modereg.hello_modes(),
            readiness=modegate.report(live, live.ready.revs),
            scene=robotjson.SCENE,
            power=s.status().state,
            **emutime.state(s.clock),
            build=BUILD,
            kind=machine_spec.kind,
            rig=PLATFORM,
            spec=str(machine_spec),
            device=machine_spec.device,
            ratio=live.ratio,
            home=plant.home.tolist(),
            safety=safety,
            balance={
                "target": list(ControlSpec().target),
                "tiltMax": cap,
                "plateTop": float(plant.plate_top),
                "radius": float(ball_spec.radius_mm),
                "kind": ball_spec.name,
            },
            extra={"level": level_said(), **_sim_hello(live, s, plant, cap), **realroutines.hello(live)},
        )
    )


def _sim_hello(live, s, plant, tilt_max: float) -> dict:
    """hello.sim on the emulated machine (host/emu/emuworld.py hello); none on a real one."""
    sim = emuworld.hello(live, s.runner.rate, plant.plate_top, tilt_max)
    return {} if sim is None else {"sim": sim}


_MODE_STATES = (
    ("script", ScriptRun),
    ("move", Go),
    ("stream", Stream),
    ("est", Balance),
)  # (stream: its filter's bandwidth, what the follow knob set, #390; est: live Balance ball estimate, #1225)


def mode_states(h) -> dict:
    """The running mode's own state under its frame key (script, move, stream, est); the others None. Under the tick's lock."""
    return {key: h.mode.state(h.t) if isinstance(h.mode, kind) else None for key, kind in _MODE_STATES}


def frame(live) -> dict:
    """The frame now. The host's state is read under the tick's lock (a copy); the joints are solved after it, off the tick."""
    from host.session import hostframe  # see hello  # lazy: defers coal/mujoco/numba/scipy

    s, spec = live.snapshot()
    is_absent = isinstance(s.machine, AbsentMachine)
    plant = s.ready()[0]
    h, run = s.host, s.runner
    with run.lock:
        link = dict(
            s.machine.stats
        )  # (before the status: a count that says an Enable was processed is never read beside a status from before it, #984)
        st = s.machine.status()
        motor = (
            s.machine.motor_supply()
        )  # the G474's motor supply switch as its last HEALTH said (None: no switch to tell)
        # what the host's silence did, as its last HEALTH said (None: not measured yet)
        quiet = s.machine.host_silence()
        keeper = (
            s.keeper
        )  # (the whole-turn continuity: host/safety/lastpose.py; a session without one holds no legs in doubt)
        blk = hostframe.block(
            h, st, s.machine.hold_enable, doubted=() if keeper is None else keeper.doubted, motor=motor, silence=quiet
        )
        can = hostframe.can(
            h, s.machine, spec.kind, run.failed, waiting=s.waiting, back=st.back
        )  # (under the tick's lock)
        blk["power"]["next"] = hostframe.next_steps(
            h,
            s.machine,
            spec.kind,
            run.failed,
            recal=hostframe.recal_legs(s.calib, keeper),
            waiting=s.waiting,
            back=st.back,
        )
        t, mode, failed = run.clock.now(), mode_of(s), run.failed
        time_ = emutime.state(run.clock)  # (an emulator's pause and timescale; a real machine's: never paused, k 1)
        lost = s.machine.lost  # (host/rtclient/machine.py: why the link is down, None while it is up)
        states = mode_states(h)
        tripped = run.tripped
        board = stopnote.noted(
            boardstate.classify(
                facts(s.machine, is_absent, st, lost, failed, "idle" if at_rest(s) else mode, h.lost, tripped, motor)
            ),
            s.machine,
        )
    waiting = realturn.waiting_view(
        s
    )  # (off the tick's lock as the joints are: it solves the camera's pose; Session.report reads it the same way)
    blk["power"]["next"] = realturn.next_commands(blk["power"]["next"], waiting, st.back)
    blk["power"]["waiting"] = waiting
    d = hostframe.drawn(plant)
    tj = d.target(blk["setpoint"])
    drawn = blk["pose"]
    if (
        blk["lost"] and blk["q"] is not None
    ):  # no pose: draw the nearest one the encoders' angles close on, not the stale pose
        near = h.finder.nearest(np.asarray(blk["q"], float))
        drawn = near.tolist() if near is not None else drawn
    j = d.target(drawn)
    if j is not None:
        live.joints = j  # an unsolvable pose (past the reach): the pages keep the last
    elif live.joints is None:
        live.joints = d.target([0, 0, 0, 0, 0, 0]) or []
    j = live.joints or []
    return hostframe.envelope(
        t=round(t, 4),
        w=time.perf_counter(),
        q=[x for leg in j for x in leg],
        pose=drawn,
        mode=mode,
        **time_,
        rt=emuworld.rt(live, time_["k"]),
        driver=leases.driver(live),
        lease=leases.lease_frame(live),
        power_can=can,
        machine=machine(spec, lost, absent=is_absent),
        motor_supply=motor,
        board=board,
        host={
            "t": t,
            "mode": mode,
            **blk,
            "target": blk["setpoint"],
            "targetJoints": tj,
            **hostframe.no_mode(**states, certifying=_planning(live), **_walk(live)),
            "link": json_safe(link),
            "tick": run.jitter(),
            "failed": failed,
            "tripped": tripped,
            "late_frames": live.late_frames,
            "recording": realsessionrec.state(live, t),
            "auto_record": live.recs.auto.on,
            "zeros": zerocheck.frame_block(live),
            "recalibrate": live.recal.view(),
            "park": live.idle.view(s),
            "moved": live.idle.moved,
        },
        **({"sim": sim} if (sim := emuworld.sim_block(live, time_)) is not None else {}),
        **_cal_block(live),
        consistency=live.consistency.view(live.session.machine),
    )


def _cal_block(live) -> dict:
    """The frame's `cal` block: the IMU tilt watch's snapshot, when the rig has one (none: no block)."""
    parts = {k: w.snapshot() for k, w in (("tilt", live.tilt),) if w is not None}
    return {"cal": parts} if parts else {}


def facts(
    m,
    absent: bool,
    st,
    lost: str | None,
    failed: str | None,
    mode: str,
    pose_lost: str | None,
    tripped: str | None = None,
    motor=None,
) -> boardstate.Facts:
    """The board state's facts now (host/safety/boardstate.py), under the tick's lock: `m` the session's machine (the one `st` was read
    from: a swap meanwhile is the next frame's), `st` its status, `lost` its link."""
    if absent:
        cause, why = m.reason()
        return boardstate.Facts(absent=cause, absent_why=why, host_dead=failed)
    return boardstate.Facts(
        host_dead=failed,
        link_lost=lost,
        unread=tuple(unread(st)),
        back=tuple(st.back or ()),
        state=st.state,
        fault=st.fault,
        pose_lost=pose_lost,
        qok=int(m.qok),
        held=m.hold_enable,
        mode=mode,
        tripped=tripped,
        motor=motor,
    )


def machine(spec, lost: str | None, absent: bool = False) -> dict:
    """frame `machine` (the playground's pill): {kind, link: connected | link_down | no_device, why, device, sn}. `sn`: the spec's serial
    (real:sn:). `absent`: no device behind the session yet (host/machine/absent.py); its `why` is the retry's last word."""
    if absent:
        return {"kind": spec.kind, "link": "no_device", "why": lost, "device": None, "sn": spec.serial}
    return {
        "kind": spec.kind,
        "link": "connected" if lost is None else "link_down",
        "why": lost,
        "device": spec.device,
        "sn": spec.serial,
    }


def _planning(live) -> dict | None:
    """A certification being made and planned (host/served/realmove.py, realscripts.py, realmodes.py): the simulation's `certifying`: what
    (`kind`, `name`, …), its stage and `percent`. The percent is the whole certification's (one per start, across its worker calls): 0..100,
    never goes back; a word is at most 99 and 100 is said at the call's finish (certify.Watch); a stage not measured has no percent."""
    w = live.planning
    return None if w is None else w.state()


def _walk(live) -> dict:
    """The stream's `limit` (why its last walk stopped short) and `walking` (a target not handed on yet): the simulation's frame keys, from the
    served machine's wall (host/served/realwall.py); none on a rig without one."""
    w = live.wall
    return {} if w is None else {"limit": w.limit, "walking": w.walking}
