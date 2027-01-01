"""The emulated machine as a whole: the C firmware (host/emu/applib.py AppC, the real build's safety layer on) over the
co-simulation world (host/emu/world.py, its drives keeping their settings page), on a plant adapter
(host/emu/plants.py). Cold: lying on its stops, the firmware booting from the host's CONFIG; its calibration (`calib`: the
CONFIG the host must send, the homing turn counts of where the cranks landed against where the encoders say) is what a host
reads from the emulator (host/emu/emulator.py prints it).

`booted`: the machine as a session left it (on, at pose 0, holding): the cold machine is configured, enabled and walked to pose 0
by a stand-in host (`bring_up`) in link time before anyone connects, and that host goes on holding it (`Ghost`) until a real one
speaks (the firmware faults a silent PC after 250 ms, so a host that connects late would find a fault, not a machine on)."""

from __future__ import annotations

import math
from dataclasses import dataclass
from pathlib import Path

import numpy as np

from hw.ball import BENCH
from hw.drive import REPLY_LATE
from host.base.rigdata import HOME_TOL
from host.link import wire
from host.base.fwcfg import const
from host.machine.motorsupply import DWELL_S
from host.base.linkvocab import RATIO
from host.link.calmodel import IDENTITY, Calib
from host.machine.machine import machine_clocks

from . import applib as A
from .drivelink import abs_qz
from . import lib as c
from .plants import CrudePlant, MjcfPlant, MujocoPlant
from .record import record
from . import world as emu_world

LANDING = 1.5  # s a cold machine is left to fall onto its stops
FIFO = 3  # the G474's CAN TX FIFO depth per bus (hal_can.c TXQ)
FW_ID = 0xC0DE  # what the emulated firmware reports (the real build's is a hash of its source)
WALK_RATE = math.radians(
    3.0
)  # rad/s a booted machine's cranks are walked to pose 0 at (bench.recover walks at 5 deg/s)
STREAM = 1.25e-3  # s: the host's 800 Hz


def zero_error(abs0: np.ndarray, ratio: float | np.ndarray = RATIO) -> np.ndarray:
    """The encoders' zero error per leg, crank rad: q = crank + err, within half a motor turn (docs/bringup.md §2)."""
    turn = 2 * math.pi / ratio
    return (abs0 / ratio + turn / 2) % turn - turn / 2


def homing_turns(
    abs0: np.ndarray, land: np.ndarray, err: np.ndarray | None = None, ratio: float | np.ndarray = RATIO
) -> np.ndarray:
    """The homing turn counts that put each leg's q at its encoder angle `land` plus `err` (crank rad): the single-turn encoder's fraction, as the
    firmware reads it (the 14-bit count, abs_qz: the readback's own quantizer, #835). `err`: the zero error of the frame the host's calibration
    is in (q = crank + err); None: the magnets' own, within half a turn.
    A calibration's turns and zero are one measurement, so they share a frame: a machine whose magnets moved since (a hidden zero) gives `err` of the
    frame the host knows, never the magnets' own window, or a leg whose residue crossed the single-turn wrap would carry a whole turn the zero does not (#442)."""
    frac = abs_qz((ratio * land + abs0) % (2 * math.pi)) / ratio
    return np.round((land + (zero_error(abs0, ratio) if err is None else err) - frac) / (2 * math.pi / ratio)).astype(
        int
    )


@dataclass
class Board:
    world: emu_world.World
    app: A.AppC
    calib: Calib
    err: np.ndarray  # the encoders' zero error per leg, crank rad (q = crank + err)
    ghost: Ghost | None = None  # a booted machine's stand-in host, until a real one speaks
    app_kw: dict | None = None  # how the firmware is built (AppC's: fifo, lib), for a reboot
    powered: bool = False  # `build`'s: the supply's switch was closed at the boot

    def reboot(self, reset: int, switched: bool = False) -> None:
        """The firmware powers up again (reset cause `reset`: host/emu/applib.py), the drives and the shafts as they are. On a `powered` board that is the MCU
        reset under live drives of a fixture (the C core reads no switch: `drives_switched` False, as that fixture always had it, #594): the boot is as fast
        as the drives' state allows, and a `power motor off` after it is the no-op the build's own start no longer has; on the bench a reset darkens the
        supply (#511), which the unpowered board's reboot does. `switched`: a `powered` board's core reads the switch as the bench's does (the boot's FW_UP_READY of
        silence before the first angle, #599), the supply as it stood."""
        kw = {**(self.app_kw or {}), **({"drives_switched": False} if self.powered and not switched else {})}
        self.app = self.world.fw = A.AppC(self.world.p.t, reset, fw_id=FW_ID, **kw)
        if self.powered:
            self.world._pin = (
                self.world._pin_now()
            )  # (the unswitched core's pin is no edge: the supply stays, as the fixture's reset always left it)
        self.world.sent.clear()


def _plant(m: c.Machine, plant: str, mjcf: str | None, abs0, clocks, log, rng, ball, mech, lash):
    """(`build`'s plant adapter, the encoders' angles at pose 0: kin/mech.py pose0 for the identified machine, else zero)."""
    if (mjcf is None) != (m.name == "stewart" or plant == "crude"):
        raise ValueError(f"{m.name} on the {plant} plant: {'takes no' if mjcf else 'needs a'} --mjcf")
    if plant == "crude":
        if mech is not None:
            raise ValueError("the crude plant has no links to lay out from identified legs (--plant mujoco)")
        # the cold crude machine starts at home, within the bench's home tolerance: its reference (CONFIG q_ref = home, #517) is then
        # inside the firmware's 5.6 deg ambiguity gate at power-on. A keyframe of up to 51 deg (the old draw) put a leg outside it (#566)
        h, ratio = math.radians(HOME_TOL), np.array(m.ratio)
        return CrudePlant(abs0, clocks, ratio * rng.uniform(-h, h, m.n), log, ratio=ratio), np.zeros(m.n)
    if plant != "mujoco":
        raise ValueError(f"plant {plant!r}: mujoco or crude")
    if mjcf is not None:
        joints = Path(__file__).with_name(f"{m.name}.toml")
        return MjcfPlant(mjcf, abs0, clocks, log, m.ratio, joints), np.zeros(m.n)
    mp = MujocoPlant(abs0, clocks, log, ball, mech=mech, lash=lash)
    mp.run_to(round(LANDING / mp.dt))
    return mp, mp.plant.encoder0


def build(
    seed: int = 0,
    plant: str = "mujoco",
    booted: bool = False,
    ball: str = BENCH,
    fifo: int = FIFO,
    lib=None,
    jitter: tuple[float, float] | None = REPLY_LATE,
    mech: np.ndarray | None = None,
    lash: np.ndarray | None = None,
    keep: int | None = None,
    addr: list | None = None,
    powered: bool = False,
    machine: str = "stewart",
    mjcf: str | None = None,
) -> Board:
    """A cold machine (or, `booted`, one left on at pose 0) on the plant adapter `plant` ('mujoco' | 'crude'), drawn from `seed`. `fifo`: the
    port's TX FIFO depth (the G474's 3; 0: unbounded); `lib`: another build of the core (None: host/emu/lib.py's); `jitter`: the drives' reply
    lateness (host/emu/world.py `_late`; None: none). `mech`: the identified legs (kin/mech.py, 66; the mujoco plant only) and `lash` their
    drives' backlash (rad, 6): the machine is that one, and the calibration the host knows is its zero (crank = q + zero: encoders at pose 0
    less the error; the encoders read the cranks less the backlash, plant/plant.py `off`).

    `machine`: which of firmware/g474/machines/ is built and wired; one other than the Stewart runs on `mjcf` (its own model; plant 'mujoco')
    or the crude plant. A machine whose board has no supply switch has its drives fed from the start (the host computer's supply: `powered`
    means nothing to it; a late supply is `world.motor(False)`, later `world.motor(True)`)."""
    m = c.machine(machine)
    if machine != "stewart" and (booted or ball != BENCH or mech is not None or lash is not None):
        raise ValueError(f"{machine}: booted, ball, mech and lash are the Stewart's")
    rng = np.random.default_rng(seed)
    clocks, abs0, log = (
        machine_clocks(rng, m.n)[0],
        rng.uniform(0, 2 * math.pi, m.n),
        record(keep),
    )  # keep: host/emu/record.py
    p, enc0 = _plant(m, plant, mjcf, abs0, clocks, log, rng, ball, mech, lash)
    ratio = np.array(m.ratio)
    land = p.cranks()
    err = zero_error(abs0, ratio)
    legs = IDENTITY.legmap[: m.n]
    calib = Calib(
        legs,
        IDENTITY.sign[: m.n],
        tuple(int(k) for k in homing_turns(abs0, land, ratio=ratio)),
        tuple(float(z - e) for z, e in zip(enc0, err, strict=True)),
        current_ma=(m.current_ma,) * m.n,
    )  # (zero: crank = q + zero)
    kw = {
        "fifo": fifo,
        "lib": lib,
        "drives_switched": m.switched,
        "machine": machine,
    }  # (a switched board's drives are fed through the motor supply's switch, which starts off, #511; `powered` closes it below)
    # (no calibration: the boot waits for the host's CONFIG; `powered`: booted a dwell ago, so the switch may close now: the firmware refuses an ON inside
    # the off-dwell of its boot)
    powered = powered and m.switched
    app = A.AppC(p.t - (DWELL_S + 0.01 if powered else 0.0), 0, fw_id=FW_ID, **kw)
    world = emu_world.World(
        abs0,
        None,
        None,
        clocks,
        fw=app,
        plant=lambda _: p,
        log=log,
        jitter=jitter,
        seed=seed,
        keep=keep,
        addr=addr,
        believed=legs,
    )  # (the CONFIG the host sends is the identity legmap, whatever the wiring)
    board = Board(world, app, calib, err, None, kw, powered)
    # `powered`: the switch is closed at boot, as the host's `power motor on` does it (a fixture's machine that skips the host's power-up; the host's
    # `power motor off|on` then act as on the bench, #594). Else the bench's start:
    if not m.switched:
        world.motor(True)  # the supply and the controller come up together
    elif powered:
        switch_on(board, dwelt=True)
        configure(
            board
        )  # (the boot's own wait, FW_UP_READY, would be 2 s of the fixture's every session; the host's CONFIG of the same wiring leaves a firmware that is off as it is)
    else:  # the bench's start: every drive is dark until the host's `power motor on` (its supply is off, the core told so), #511
        for dv in world.p.drives:
            dv.cut()  # (a `fault <leg> mute off` brings one back at once, disabled: DriveLink.fed)
    if booted:
        bring_up(board)
    return board


class Ghost:
    """A stand-in host: 800 Hz TARGETs for `q` with tags of its own (negative: before any real host's), until `board` hears a real one."""

    def __init__(self, board: Board, q):
        self.board = board
        self.q = np.asarray(q, float)
        self.k = 0
        self.next = board.world.p.t

    def feed(self, t: float) -> None:
        while self.next <= t:
            self.board.app.rx(t, wire.encode(wire.Target(-1e3 + self.k * STREAM, self.q)))
            self.k, self.next = self.k + 1, self.next + STREAM

    def next_due(self) -> float:
        return self.next


def run_to(board: Board, t_end: float, ghost: Ghost | None = None) -> None:
    """The world on to `t_end` (plant s), the ghost's frames fed as they fall due."""
    w = board.world
    while w.p.t < t_end:
        step_to = min(t_end, ghost.next_due() if ghost else t_end)
        w.advance(max(step_to, w.p.t + w.p.dt))
        if ghost:
            ghost.feed(w.p.t)
        w.emit()


def _wait(board: Board, state: str, limit: float, ghost: Ghost | None = None) -> None:
    end = board.world.p.t + limit
    while board.app.state != state:
        if board.world.p.t > end:
            raise RuntimeError(
                f"the emulated firmware did not reach {state!r} in {limit} s: {board.app.state} {board.app.status(0.0)['fault']!r}"
            )
        run_to(board, board.world.p.t + 0.01, ghost)


def switch_on(board: Board, dwelt: bool = False) -> None:
    """The host's `power motor on`, as the bench's host gives it: MPWR ON, then the drives power up by themselves (each in its own time, host/emu/world.py
    motor), and the run waits for the last one to be over (UP_MAX: the last enable, the wait, the boot's reads). `dwelt`: the firmware booted a dwell ago
    (a powered start's), the off-dwell needs no run."""
    w, app = board.world, board.app
    if not dwelt:
        run_to(
            board, w.p.t + DWELL_S
        )  # the off-dwell first: the core refuses an ON inside it (host/machine/motorsupply.py)
    app.rx(w.p.t, wire.encode(wire.MpwrCmd(1, wire.MPWR_ON)))
    w.emit()
    run_to(board, w.p.t + emu_world.UP_ENABLE[1] + const("UP_READY") + 0.25)


def configure(board: Board) -> None:
    """The board's own CONFIG (by a stand-in host), and the run to its `off`: the boot's reads and waits are over."""
    w, app = board.world, board.app
    app.rx(w.p.t, wire.encode(board.calib.config(1)))
    w.emit()
    _wait(board, "off", 10)


def bring_up(board: Board) -> Ghost:
    """CONFIG, Enable and a walk to pose 0 (crank 0), by a stand-in host; the ghost that keeps holding it is left on `board.ghost`."""
    w, app = board.world, board.app
    if not app.motor_on():  # the bench's start is dark: the supply goes on first, the drives power up, then the CONFIG
        switch_on(board)
    if app.state != "off":  # (a powered start's CONFIG is done)
        configure(board)
        app.up_bytes()  # (no host was there: the switch's and the CONFIG's answers are nobody's, as in bring_up)
    run_to(board, w.p.t + 0.5)  # (the drives answered; the platform at rest: Enable refuses while it moves)
    app.prove(False)  # (the start is a machine left on: its Enable was made, check stroke and all, before)
    app.rx(w.p.t, wire.encode(wire.PowerCmd(2, "enable", None)))
    w.emit()
    start = w.p.cranks() + board.err  # (in the firmware's own coordinates: what its q says)
    ghost = Ghost(board, start)
    _wait(board, "on", 10, ghost)
    app.prove(True)
    t0, walk = w.p.t, float(np.abs(start - board.err).max() / WALK_RATE)
    while w.p.t < t0 + walk + 1.0:
        ghost.q = board.err + (start - board.err) * max(0.0, 1.0 - (w.p.t - t0) / walk)
        run_to(board, w.p.t + STREAM, ghost)
    app.up_bytes()  # no host was there: a G474 holds nothing unconfigured (usb_cdc.c), so the boot's frames are gone, not served to the first
    board.ghost = ghost  # real host (whose handshake read an `off` STATUS of this boot: it sent a CONFIG into a machine that was on, or never stopped it)
    return ghost
