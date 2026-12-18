"""How a hub's session is opened: Session.open's arguments past the machine's spec, kept by the hub's live session (RealLive.opening; opened by Session.opened) so
every session it opens again is opened as the first was: a device that comes back (host/served/relink.py), and on the emulated machine a
power-cycle or a new ball (host/emu/emureset.py: sim.reset, sim.kind, a new emulator).

The emulated machine's own (ball, booted, camera) are its launch's (host/emu/process.py launch); the session's twin is built for the same
ball (host/served/realsession.py: one ball, the emulator's and Balance's). A real G474 runs at scale 1: the scale is the emulator's link clock."""

from __future__ import annotations

from dataclasses import dataclass
from hw.ball import BENCH


@dataclass(frozen=True)
class Opening:
    scale: float = 1.0  # link s per wall s (the emulated machine's shared clock; a real G474's is 1)
    log_path: str | None = None  # the session's event log (host/base/eventlog.py)
    ball: str = BENCH  # the ball the host believes it has (a name of BALLS): its twin's, Balance's; the emulator's too unless `truth`
    booted: bool = False  # the emulator on at pose 0, not cold on its stops (a new ball on a machine that was on)
    camera: str = "none"  # host/served/realsensor.py's spec ("emu": the emulator's camera looks at its ball)
    stage_max: str | None = (
        None  # the furthest ladder stage this deploy opens (--stage-max, SP2_STAGE_MAX; host/session/modegate.py): None opens none
    )
    powered: bool = False  # the emulated machine's motor supply on at its launch: the bench and the emulator start dark (#511); booted implies it
    truth: str | None = (
        None  # the emulator's physical ball when it is not the one the host believes (hw/ballsample.py spec: rand:<seed>, tennis:roll_s=..): None, `ball` itself
    )
    zeros_doubted: str | None = (
        None  # the eval hook (host/server.py --zeros-doubted): the emulated machine's zeros injected-doubted at its launch (calrun.zeros.inject), with this detail
    )
