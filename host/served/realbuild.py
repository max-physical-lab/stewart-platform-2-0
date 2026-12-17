"""The served machine's construction (host/served/reallive.py): the gate a real machine's session has (always open: a driven machine cannot park)
and `build`, the session made from a machine spec (the calibration gate, the link, the rig's facts). Slow: hwc.serve runs it in an executor."""

from __future__ import annotations

import logging

from typing import Any

from hwc.serve.gate import Gate

from host.session import machsel
from host.session.scriptrun import ScriptRun  # the crank rig's run (the engine takes its constructor)
from host.contract import verbs
from host import jsonlog
from host.base import heap, progress
from host.rtclient import env as rtenv
from core import paths
from ..cal.calstore import CalStore, Conflict
from host.base.linkvocab import LinkError
from . import realwarm
from .emurate import RateGovernor
from .realpowerup import Powerup
from host.rules.opening import Opening
from host.base.rate import HOST_HZ
from . import tickwarm
from .realsession import Session
from .realtwin import Twin, shared
from host.base.worker import Worker
from host.camera.visionwork import judge_worker
from core.rig import rig_of
from hw.servo import load

_LOG = logging.getLogger("host.served.realbuild")


class RealGate(Gate):
    """Open whoever watches: a machine that is driven cannot park. `watch` only records (the frame thread sends while watched)."""

    @property
    def open(self) -> bool:
        return True


class _Judge:
    """The judge child the vision users share (host/camera/visionwork.py). The session owns it: the last companion, stopped after its users.
    It closes only when no user's thread runs: a user that did not stop may still be judging through it (stop() returns False then)."""

    def __init__(self, worker: Worker, users: list[Any]):
        self.worker, self.users = worker, users

    def start(self) -> None:
        pass  # (its users start it: VisionCal's warm-up)

    def stop(self) -> bool:
        if not all(u.ended() for u in self.users):
            return False
        self.worker.close()
        return True


def attach(live, rig_kind: str, runs_dir: str) -> list:
    """The served rig's own parts. The crank-level rig: its Engine (host/cranklevel/rigengine.py), which takes over the session's one tick (the runner
    ticks it at 800 Hz; the platform's Host is not ticked) and is a companion (braked when the session closes). The platform rig: its wall
    (host/served/realwall.py: the simulation's stream walks and slider ranges). Both: the vision calibration (host/camera/visioncal.py), and
    their one judge child (host/camera/visionwork.py) is shared through its FIFO. Returns the companions it added."""
    live.rig_kind = rig_kind
    first = len(live.companions)
    # the vision calibration: both rigs, its stream from the start (the slip guard, #374), Live off
    from ..camera.visioncal import VisionCal  # lazy: defers aiohttp/numba

    rig = rig_of()
    judge = judge_worker(
        rig
    )  # one lazy child for all (started by the first judgement): a judgement waits at most one Live judge call
    try:  # (a failure below closes it: nothing else has started)
        live.vision = VisionCal(live, rig, worker=judge, emulated=live.spec.kind == "emu")
        users: list[Any] = [live.vision]
        live.companions.append(live.vision)
        if rig_kind != verbs.CRANK:
            from .realwall import RealWall  # lazy: defers numba

            live.wall = RealWall(live)
            live.companions.append(live.wall)
            from host.calrun.tiltwatch import (
                TiltWatch,
            )  # lazy: defers scipy; the hub's one IMU detector (host/rules/zeroswatch.py, #992, #1033)

            live.tilt = TiltWatch(live)
            live.companions.append(live.tilt)
        else:
            from host.cranklevel.rigengine import (
                Engine,
            )  # (the platform's processes do not need the crank rig)  # lazy: defers numba
            from host.calrun import (
                calwrites,
                trimsettle,
            )  # the crank rig's zero writer (its whole-turn fold)  # lazy: defers numba

            live.crank = Engine(
                live.session,
                runs_dir,
                machine=str(live.spec),
                persist_zero=calwrites.fold_zero_apply,
                settle=trimsettle.settle_trim,
                make_run=ScriptRun.for_start,
            )
            live.crank.on_install = (
                live.stops.thaw_if_no_stop
            )  # the crank drives' install choke (Engine.installed): the Stop's freeze thaws through it
            live.crank.stop_epoch = lambda: live.stops.admitted_epoch(
                None
            )  # the Stop admission the crank Enable checks (round 19 #219)
            live.crank.check_stop = live.stops.check
            live.crank.stop_pending = live.stops.pending
            live.companions.append(live.crank)
        live.companions.append(_Judge(judge, users))  # last: stopped after both users
    except BaseException:
        judge.close()
        raise
    return live.companions[first:]


def adopt_rig(live) -> None:
    """A session was adopted on the crank-level rig: its Engine is made for it (it holds the session), with the parts that share its judge. The parts a
    session before it had are stopped and dropped first, so a demote and an adopt again leave one set, started (a companion added after the hub started
    is never started by `RealLive.start`). The platform rig has nothing per session: its parts live from the hub's start (`companions`)."""
    old, live.rig_parts = live.rig_parts, []
    live.end.stop_each(old)
    live.companions = [c for c in live.companions if c not in old]
    live.rig_parts = attach(live, live.rig_kind, str(paths.runs_dir()))
    if live.thread.is_alive():
        for c in live.rig_parts:
            c.start()


def companions(live, spec: machsel.MachineSpec) -> None:
    """The hub's own companions, the same whether its first session has a device behind it or not (a session the relink adopts later runs with them):
    the wait for the motor power, the served rig's parts (`attach`; the crank-level rig's engine is made when a session is adopted: RealLive.adopt),
    the unplug watch of a device by serial."""
    kind = machsel.rig_kind()
    live.companions.append(
        Powerup(live)
    )  # a G474 whose drives give no read stays connected and asks them again (host/served/realpowerup.py)
    live.companions.append(
        RateGovernor(live)
    )  # an emulated hub runs its time slower when nobody uses it or it cannot keep up (host/served/emurate.py)
    if live.absent and kind == verbs.CRANK:
        live.rig_kind = kind  # (its engine is made for a session: adopt_rig)
    else:
        live.rig_parts = attach(live, kind, str(paths.runs_dir()))
    if (
        spec.serial is not None
    ):  # a device by serial: a pulled cable is taken down to absent, and looked for again (host/served/relink.py)
        from .relink import Unplug  # lazy: defers numba

        live.companions.append(Unplug(live))


def absent(spec: machsel.MachineSpec, opening: Opening, emit, lease, e: BaseException, twin: Twin | None = None):
    """The hub's live session with no device behind it (host/machine/absent.py): served, frames say `no_device`, and host/served/relink.py looks for the
    device until it is there; then RealLive.adopt takes its session over. The ratio is the drive's, as with a device."""
    from hw.params import drive  # lazy: keeps host.server startup unchanged

    from .reallive import RealLive  # lazy: breaks import cycle
    from .relink import Relink  # lazy: defers numba

    rig = rig_of()
    from .relink import cause_of  # lazy: defers numba

    live = RealLive(
        Session.absent(str(e), cause_of(e), twin=twin),
        spec,
        rig,
        emit,
        lease,
        drive(rig, load()[1]["j0"])["ratio"],
        opening=opening,
        twin=twin,
    )
    live.companions.append(Relink(live, spec))
    companions(live, spec)
    return live


def settle() -> None:
    """What the tick calls, loaded (host/served/tickwarm.py), then the server's heap frozen, warm, before this process's first session, present or
    absent (host/base/heap.py). Stale assets (the motion space refuses: SpaceError) freeze it cold: an absent hub is still served, and a present
    one's open refuses with the same SpaceError."""
    from space.runtime import SpaceError  # lazy: defers coal and the space package (until the build)

    tickwarm.warm()
    try:
        heap.settle(shared)
    except SpaceError as e:
        jsonlog.event(_LOG, logging.WARNING, "heap_cold", f"realbuild: the heap is frozen without its warm-up: {e}")
        heap.settle()


def require_rtcore() -> None:
    """A REAL session runs on the rtcore daemon or does not start (#1346 A2): `build` calls it for a REAL spec before anything is opened.
    The runner decision and the refusal's wording live in env.py (rtenv.real_refusal, placed there by the Boss's decision on #1346)."""
    why = rtenv.real_refusal()
    if why is not None:
        raise machsel.MachineRefused(why)


def build(spec: machsel.MachineSpec, opening: Opening, emit, lease):
    """The session, not started: the calibration gate and the link (MachineRefused / LinkError say why not), the twin's facts the
    frames and Balance need, the drive's ratio; Session.open returns once the G474 is ready (its reads valid, its clock fitted: not
    ready within its ready_timeout: refused). Slow (seconds): hwc.serve runs it in an executor. The twin is the hub's: made here, handed to
    every session the hub opens (a relink's too), and closed with the hub (RealLive.twin; a build that fails closes it). The runner check
    (require_rtcore) comes first for a REAL spec: a refused start opens nothing. An emu spec is not checked: the check is the REAL start's (#1346 A2)."""
    if spec.kind == "real":
        require_rtcore()
    settle()
    twin = Twin(opening.ball)
    try:
        return _build(spec, opening, emit, lease, twin)
    except BaseException:
        twin.close()
        raise


def _build(spec: machsel.MachineSpec, opening: Opening, emit, lease, twin: Twin):
    from hw.params import drive  # lazy: keeps host.server startup unchanged
    from host.session import (
        hostframe,
    )  # the platform's IK kernels: loaded here, and only by the platform rig's process  # lazy: defers coal/mujoco/numba/scipy

    from .reallive import (
        RealLive,
    )  # reallive imports this module: the class is looked up when built  # lazy: breaks import cycle

    try:
        spec = machsel.resolve(spec)  # (the port of a real:sn:<serial> now: the frames and the pill name it)
    except (
        machsel.NoDevice
    ) as e:  # not plugged in: the hub is still served, absent until the device comes (host/served/relink.py)
        return absent(spec, opening, emit, lease, e, twin)
    progress.plan()  # the page's loading screen (hwc.serve.warming): the warm-up's steps, then the machine
    rig = rig_of()
    realwarm.models(rig, HOST_HZ)  # before the link opens: its tick starts with it
    progress.step(progress.OPEN)
    # The port is claimed BEFORE Session.opened reads the calibration, under the calibration store's lock (CalStore.claim_serial): every write
    # is checked under that same lock (CalStore._refuse_if_held), so one either landed before the claim (this open reads it) or is refused.
    # Released on any failure.
    token = None  # the claim's token (CalStore.claim_serial): the live session holds it, and whoever lets the port go passes it
    if spec.device is not None:
        try:
            token = CalStore().claim_serial(spec.device, f"host.server {spec}")
        except Conflict as e:  # the calibration's lock stayed taken (a write under way): refused for now, the page retries as for a busy port
            raise machsel.MachineRefused(f"the calibration is being written; try again: {e}") from e
    try:
        s = Session.opened(spec, opening, twin)
    except BaseException as e:
        if token is not None:
            CalStore().release_serial(token)
        if isinstance(
            e, LinkError
        ):  # the G474 is there but not ready (motor power off: no encoder reads): served absent with why, and
            return absent(
                spec, opening, emit, lease, e, twin
            )  # relink.py opens it again until it is ready. A refusal here left the page rebuilding forever (#379)
        raise
    try:
        planned = realwarm.planner(s)  # its own process builds while the rest of this does
        live = RealLive(s, spec, rig, emit, lease, drive(rig, load()[1]["j0"])["ratio"], opening=opening, twin=twin)
        live.port.serial_token = token
        companions(live, spec)
        hostframe.drawn(s.ready()[0]).target([0, 0, 0, 0, 0, 0])  # its IK kernels loaded now, not by the first frame
        planned()  # the planner's first plan (host/served/realwarm.py): the first Go plans as fast as the next
    except BaseException:
        try:
            s.close()
        finally:
            if token is not None:
                CalStore().release_serial(token)
        raise
    return live
