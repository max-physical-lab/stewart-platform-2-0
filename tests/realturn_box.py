"""The G474-emulator realturn tests' shared rig: a plant clock, a plant-fed camera, the waiting session and the power-gap steps.
Used by tests/test_realturn_emu.py and tests/test_realturn_nocam_emu.py."""

from __future__ import annotations

import math
from pathlib import Path
from types import SimpleNamespace

import numpy as np

from evals.collapse import put
from host.emu.cmachine import CMachine
from host.link.calmodel import TURN
from host.safety.lastpose import Keeper
from host.served import realreprobe
from host.served.realpowerup import FAST_PERIOD, PERIOD
from host.served.realreprobe import Waiting
from host.served.realturn import Turns
from hwc.serve.machine.reading import Reading
from kin.crank import ZERO, CrankIK
from space.scene import home_pose
from space.trajectory import place
from tests.livestub import session_stub

LEG = 2
SEED = 1
MOVE = (
    0.3 * TURN
)  # rad, crank: past the G474's quarter-turn window, so its origin refuses the leg's residue (fw_turn.c AMBIGUOUS)
GAP = 8000  # plant steps (0.1 ms each: 0.8 s) the drives are off before the plate moves: the G474 judges the silence at ~0.6 s (3 × 150 ms
# no-reply, fw_cfg.h), so a shorter gap is no power loss to it (measured: state on and qok 0x3f through 0.45 s, fault with qok 0 from 0.6 s)
SETTLE = 1500  # plant steps the unpowered plant settles after the move
LOOKS = 60  # looks the session waits through (each: a status read and, while a leg is silent, a reprobe): 6 s of sim at the paced rate
FINISH = ("calib", 7, False)
NOISE = math.radians(0.16)  # one still's crank sd (host/cal/camnoise.py SIGMA_STILL_DEG)
FRACTION = math.radians(
    0.1
)  # a relabelled leg keeps the encoder's fraction: the G474's Δ rounding (0.05°) and no model error in the emulator


class PlantClock:
    """The plant's time: a sleep steps the plant (the look's and the keeper's clock)."""

    def __init__(self, m: CMachine) -> None:
        self.m = m

    def now(self) -> float:
        return self.m.plant.t

    def sleep(self, dt: float) -> None:
        end = self.m.plant.t + dt
        while self.m.plant.t < end:
            self.m.step()


class PlantCamera:
    """A fresh pose at every look, near home (where the camera is judged at half a turn); its cranks (`q`, G474 frame): the plant's plus `bias` on each
    leg and a still's noise. `on` False: no fresh pose."""

    def __init__(self, m: CMachine, seed: int, on: bool = True, bias: np.ndarray | None = None) -> None:
        self.m, self.rng, self.on = m, np.random.default_rng(seed), on
        self.bias = np.zeros(6) if bias is None else bias
        self.q = np.full(6, np.nan)

    def fresh(self, t: float):
        if not self.on:
            return None
        self.q = self.m.truth() + self.bias + self.rng.normal(0.0, NOISE, 6)
        return home_pose()

    def age(self, t: float):
        return 0.0 if self.on else None


class Rig:
    """What a waiting session's look reads, around the in-process G474 `m`: the keeper (the real one, on the machine: its seed at boot), the camera,
    the session's book (log, started), and the look's own Turns. The machine's Calib is the session's (its zero error is the model frame's)."""

    def __init__(self, m: CMachine, path: str, camera: PlantCamera) -> None:
        self.m = m
        self.keeper = Keeper(m, path)
        m.attach_gate(self.keeper)
        self.keeper.seed(
            m.calib, None, proved=range(6)
        )  # the session's boot reads are the reference (host/served/realsession.py start_keeper, boot_truth)
        self.logged: list = []
        self.started: list = []
        self.configs: list[dict] = []
        self.reboots: list[int] = []
        config_ref, power = m.config_ref, m.power

        def config(q_ref: dict[int, float]) -> None:
            self.configs.append(dict(q_ref))
            config_ref(q_ref)

        def power_verb(action: str, leg: int | None = None) -> None:
            if action == "reboot" and leg is not None:
                self.reboots.append(leg)
            power(action, leg)

        m.config_ref, m.power = config, power_verb  # the instance's: what the session's look calls
        zero = np.asarray(m.calib.zero_error, float)
        self.s = session_stub(
            log=SimpleNamespace(add=lambda kind, **kw: self.logged.append((kind, kw))),
            clock=PlantClock(m),
            machine=m,
            host=SimpleNamespace(
                enc=Reading(*np.zeros((3, 6))),
                t=0.0,
                finder=SimpleNamespace(camera=camera),
                ik=SimpleNamespace(
                    reach=lambda pose: (camera.q + zero, np.ones(6, bool))
                ),  # model frame: the G474 frame plus the zero error
            ),
            calib=m.calib,
            emulator=None,
            keeper=self.keeper,
            turns=Turns(),
            calib_path=str(Path(path).with_name("calibration.json")),  # no plate IMU calibration in this rig
            geom=None,
            start_keeper=lambda *a: self.started.append(a),
        )
        self.s.reprobe = lambda: realreprobe.reprobe(self.s, settle=0.5, off_wait=2.0, ping_wait=0.0)

    def kinds(self, kind: str) -> int:
        return sum(1 for k, _ in self.logged if k == kind)


def mute_drives(m: CMachine, on: bool = True) -> None:
    for leg in range(6):
        m.world.fault(leg, "mute", on=on)


def move_plate(m: CMachine, moves: dict[int, float]) -> None:
    """The plate carried to the pose whose cranks are its own plus `moves` (leg -> rad, the plant's crank qpos): the six-leg FK of the cranks, then the
    whole loop placed there (every passive joint and the plate: evals/collapse.py put), so each crank lands where it was asked and the plant pulls no
    other leg along. (Adding to one crank's qpos alone left the passive joints where they were: the weld dragged the other legs up to 24 deg and the
    moved leg ended elsewhere: 1.6 turns asked, -0.84 realised, #555.) The realised cranks are asserted, so a test names the pose it gets."""
    p = m.plant
    ik = CrankIK(p.rig)
    want = p.cranks()[0] - p.q0
    for leg, rad in moves.items():
        want[leg] += rad
    put(p, place([ik.forward(want, ZERO)])[0])
    got = p.cranks()[0] - p.q0
    assert np.abs(got - want).max() < 1e-6, (
        f"the plate was not placed where the cranks were asked: {np.degrees(got - want).round(4)} deg off"
    )


def power_gap(m: CMachine, moves: dict[int, float], gap: int = GAP) -> np.ndarray:
    """The motor supply off for `gap` steps (every drive: no read, no torque, `lose_enable`; without it a drive still holds its last target and
    pulls the crank back), the plate carried by `moves` (leg -> rad of crank, loop-consistent: `move_plate`) and settled unpowered (the released gearbox holds
    it: hw/params.py HOLD, 0.002 deg over the gap with no move, #515)."""
    before = m.truth().copy()
    mute_drives(m)
    for dv in range(6):
        m.world.fault(dv, "lose_enable")
    for _ in range(gap):
        m.step()
    if moves:
        move_plate(m, moves)
    for _ in range(SETTLE):
        m.step()
    return before


def look_once(rig: Rig) -> bool:
    """One look of the waiting loop, then the sleep the Powerup thread makes before the next (host/served/realpowerup.py pace: FAST_PERIOD while
    the G474 reports the drives' returns, PERIOD before). Without that sleep the looks come in no sim time, and no drive can answer between them."""
    done = realreprobe.power_step(rig.s)
    w = rig.s.waiting
    rig.s.clock.sleep(FAST_PERIOD if w is not None and w.heartbeat else PERIOD)
    return done


def recover_turn(rig: Rig) -> int:
    """Looks (paced: `look_once`) until the session is ready; the looks taken. LOOKS and an assert say when it does not finish."""
    looks = 0
    while not look_once(rig):
        looks += 1
        assert looks < LOOKS, f"not drivable after {LOOKS} looks: {rig.s.waiting.why}"
    return looks


def power_back(rig: Rig) -> float:
    """The motor power comes back: the drives answer again, the session waits for its legs (as its open does). Returns the plant s of the power."""
    mute_drives(rig.m, on=False)
    rig.s.waiting = Waiting(list(range(6)), "the motor power is off", FINISH, False)
    return rig.m.plant.t


def brake(m: CMachine) -> None:
    """`power stop` on a rig machine: from `fault` it brakes (fw_power.c stop_from); from `off` — where a
    reprobe's release leaves it — there is nothing to brake, not a failure (the policy of
    host/served/realreprobe.py _stop_if_on). Any other refusal stands."""
    try:
        m.power("stop")
    except ValueError as e:
        if "not while off" not in str(e):
            raise


def boot_machine(tmp_path) -> CMachine:
    m = CMachine(None, seed=SEED)
    m.boot()  # CONFIG and Enable at pose 0, the keeper's reference seeded at boot (no file yet)
    end = (
        m.plant.t + 0.3
    )  # (settled: every leg's position read answered afresh, as a running machine's are; at the boot's last instant a
    while (
        m.plant.t < end
    ):  # leg still arming can be past the release gate's freshness window, fw_power.c at_rest; #1804)
        m.step()
    return m
