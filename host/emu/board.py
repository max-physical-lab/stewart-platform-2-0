"""The Stewart's emulated machine: hwc/motor/emu/board.py's assembly over its plant adapter (host/emu/plants.py or the shared crude
shafts), drawn from a seed, calibrated as its host reads it (`calib`: the CONFIG the host must send).

`booted`: the machine as a session left it (on, at pose 0, holding)."""

from __future__ import annotations

import math

import numpy as np

from hw.ball import BENCH
from host.base.machines import RATIO
from host.base.rigdata import HOME_TOL
from host.link.calmodel import IDENTITY, Calib
from hwc.motor.emu import board as shared, lib as core
from hwc.motor.emu.clocks import machine_clocks
from hwc.motor.emu.drive import REPLY_LATE
from hwc.motor.emu.plants import CrudePlant
from hwc.motor.emu.record import record

from .corebuild import BUILD
from .plants import MujocoPlant

LANDING = 1.5  # s a cold machine is left to fall onto its stops


def _plant(m: core.Machine, plant: str, abs0, clocks, log, rng, ball, mech, lash):
    """(`build`'s plant adapter, the encoders' angles at pose 0: kin/mech.py pose0 for the identified machine, else zero)."""
    if plant == "crude":
        if mech is not None:
            raise ValueError("the crude plant has no links to lay out from identified legs (--plant mujoco)")
        # the cold crude machine starts at home, within the bench's home tolerance: its reference (CONFIG q_ref = home, #517) is then
        # inside the firmware's 5.6 deg ambiguity gate at power-on. A keyframe of up to 51 deg (the old draw) put a leg outside it (#566)
        h, ratio = math.radians(HOME_TOL), np.array(m.ratio)
        theta0 = ratio * rng.uniform(-h, h, m.n)
        return CrudePlant(abs0, clocks, theta0, log, ratio, m.build.vdc), np.zeros(m.n)
    if plant != "mujoco":
        raise ValueError(f"plant {plant!r}: mujoco or crude")
    mp = MujocoPlant(abs0, clocks, log, ball, mech=mech, lash=lash)
    mp.run_to(round(LANDING / mp.dt))
    return mp, mp.plant.encoder0


def build(
    seed: int = 0,
    plant: str = "mujoco",
    booted: bool = False,
    ball: str = BENCH,
    fifo: int = shared.FIFO,
    lib=None,
    jitter: tuple[float, float] | None = REPLY_LATE,
    mech: np.ndarray | None = None,
    lash: np.ndarray | None = None,
    keep: int | None = None,
    addr: list | None = None,
    powered: bool = False,
) -> shared.Board:
    """A cold machine (or, `booted`, one left on at pose 0) on the plant adapter `plant` ('mujoco' | 'crude'), drawn from `seed`. `fifo`: the
    port's TX FIFO depth (the G474's 3; 0: unbounded); `lib`: another build of the core (None: BUILD's); `jitter`: the drives' reply
    lateness (hwc/motor/emu/world.py `_late`; None: none). `mech`: the identified legs (kin/mech.py, 66; the mujoco plant only) and `lash` their
    drives' backlash (rad, 6): the machine is that one, and the calibration the host knows is its zero (crank = q + zero: encoders at pose 0
    less the error; the encoders read the cranks less the backlash, plant/plant.py `off`)."""
    m = core.machine(BUILD)
    rng = np.random.default_rng(seed)
    clocks, abs0, log = (
        machine_clocks(rng, m.n)[0],
        rng.uniform(0, 2 * math.pi, m.n),
        record(keep),
    )  # keep: hwc/motor/emu/record.py
    p, enc0 = _plant(m, plant, abs0, clocks, log, rng, ball, mech, lash)
    err = shared.zero_error(abs0, RATIO)
    legs = IDENTITY.legmap[: m.n]
    calib = Calib(
        legs,
        IDENTITY.sign[: m.n],
        tuple(int(k) for k in shared.homing_turns(abs0, p.outputs(), RATIO)),
        tuple(float(z - e) for z, e in zip(enc0, err, strict=True)),
        current_ma=(m.current_ma,) * m.n,
    )  # (zero: crank = q + zero)
    board = shared.assemble(
        BUILD,
        p,
        abs0,
        clocks,
        log,
        calib,
        err,
        fifo=fifo,
        lib=lib,
        jitter=jitter,
        seed=seed,
        keep=keep,
        addr=addr,
        powered=powered,
    )
    if booted:
        shared.bring_up(board)
    return board
