"""#508: a G474 whose plate moved more than a quarter turn on one leg while its motor power was off recovers that leg's whole turn with no person.
The G474 is the in-process emulation (host/emu/cmachine.py: the C firmware on the MuJoCo plant); the look is the real one (host/served/
realreprobe.py `reprobe`, `power_step`; the whole turn is host/served/realturn.py). The session is a stand-in with the parts the look reads: its
keeper is the real one, the camera is the plant's crank in the G474 frame plus a still's noise (or absent, or biased), and no link is involved.
Needs the built assets (`npm run assets`). Measured: the power on to drivable (plant s), and that the wait's
log and CPU do not grow across looks."""

from __future__ import annotations

import math
import re
from pathlib import Path
from types import SimpleNamespace

import numpy as np
import pytest

from evals.collapse import put
from host.emu.cmachine import CMachine
from host.link import wire
from host.link.calmodel import TURN
from host.safety import continuity as c
from host.safety.lastpose import Keeper
from host.safety.turnres import AGREE
from host.served import realreprobe
from host.served.realpowerup import FAST_PERIOD, PERIOD, Powerup
from host.served.realreprobe import Waiting
from host.served.realturn import Turns, waiting_view
from kin.crank import ZERO, CrankIK
from space.trajectory import place
from tests.livestub import session_stub

LEG = 2
SEED = 1
MOVE = 0.3 * TURN  # rad, crank: past the G474's quarter-turn window, so its origin refuses the leg's residue (fw_turn.c AMBIGUOUS)
GAP = 8000  # plant steps (0.1 ms each: 0.8 s) the drives are off before the plate moves: the G474 judges the silence at ~0.6 s (3 × 150 ms
# no-reply, fw_cfg.h), so a shorter gap is no power loss to it (measured: state on and qok 0x3f through 0.45 s, fault with qok 0 from 0.6 s)
SETTLE = 1500  # plant steps the unpowered plant settles after the move
LOOKS = 60  # looks the session waits through (each: a status read and, while a leg is silent, a reprobe): 6 s of sim at the paced rate
FINISH = ("calib", 7, False)
NOISE = math.radians(0.16)  # one still's crank sd (host/cal/camnoise.py SIGMA_STILL_DEG)


class _Clock:
    """The plant's time: a sleep steps the plant (the look's and the keeper's clock)."""

    def __init__(self, m: CMachine) -> None:
        self.m = m

    def now(self) -> float:
        return self.m.plant.t

    def sleep(self, dt: float) -> None:
        end = self.m.plant.t + dt
        while self.m.plant.t < end:
            self.m.step()


class _Camera:
    """A fresh pose at every look: the plant's crank (G474 frame) plus `bias` on each leg and a still's noise. `on` False: no fresh pose."""

    def __init__(self, m: CMachine, seed: int, on: bool = True, bias: np.ndarray | None = None) -> None:
        self.m, self.rng, self.on = m, np.random.default_rng(seed), on
        self.bias = np.zeros(6) if bias is None else bias

    def fresh(self, t: float):
        if not self.on:
            return None
        return SimpleNamespace(q=self.m.truth() + self.bias + self.rng.normal(0.0, NOISE, 6))

    def age(self, t: float):
        return 0.0 if self.on else None


class _Rig:
    """What a waiting session's look reads, around the in-process G474 `m`: the keeper (the real one, on the machine: its seed at boot), the camera,
    the session's book (log, started), and the look's own Turns. The machine's Calib is the session's (its zero error is the model frame's)."""

    def __init__(self, m: CMachine, path: str, camera: _Camera) -> None:
        self.m = m
        self.keeper = Keeper(m, path)
        m.attach_gate(self.keeper)
        self.keeper.seed(m.calib, None, proved=range(6))  # the session's boot reads are the reference (host/served/realsession.py start_keeper, boot_truth)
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
            clock=_Clock(m),
            machine=m,
            host=SimpleNamespace(
                enc=SimpleNamespace(qd=np.zeros(6)),
                t=0.0,
                camera=camera,
                ik=SimpleNamespace(reach=lambda pose: (pose.q + zero, np.ones(6, bool))),  # model frame: the G474 frame plus the zero error
            ),
            calib=m.calib,
            emulator=None,
            keeper=self.keeper,
            turns=Turns(),
            calib_path=str(Path(path).with_name("calibration.json")),  # (vouch_at_rest reads the plate IMU's calibration: none here)
            geom=None,
            start_keeper=lambda *a: self.started.append(a),
        )
        self.s.reprobe = lambda: realreprobe.reprobe(self.s, settle=0.5, off_wait=2.0, ping_wait=0.0)

    def kinds(self, kind: str) -> int:
        return sum(1 for k, _ in self.logged if k == kind)


def _mute(m: CMachine, on: bool = True) -> None:
    for leg in range(6):
        m.world.fault(leg, "mute", on=on)


def _moved(m: CMachine, moves: dict[int, float]) -> None:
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
    assert np.abs(got - want).max() < 1e-6, f"the plate was not placed where the cranks were asked: {np.degrees(got - want).round(4)} deg off"


def _power_gap(m: CMachine, moves: dict[int, float], gap: int = GAP) -> np.ndarray:
    """The motor supply off for `gap` steps (every drive: no read, no torque, `lose_enable`; without it a drive still holds its last target and
    pulls the crank back), the plate carried by `moves` (leg -> rad of crank, loop-consistent: `_moved`) and settled unpowered (the released gearbox holds
    it: hw/params.py HOLD, 0.002 deg over the gap with no move, #515)."""
    before = m.truth().copy()
    _mute(m)
    for dv in range(6):
        m.world.fault(dv, "lose_enable")
    for _ in range(gap):
        m.step()
    if moves:
        _moved(m, moves)
    for _ in range(SETTLE):
        m.step()
    return before


def _look(rig: _Rig) -> bool:
    """One look of the waiting loop, then the sleep the Powerup thread makes before the next (host/served/realpowerup.py pace: FAST_PERIOD while
    the G474 reports the drives' returns, PERIOD before). Without that sleep the looks come in no sim time, and no drive can answer between them."""
    done = realreprobe.power_step(rig.s)
    w = rig.s.waiting
    rig.s.clock.sleep(FAST_PERIOD if w is not None and w.heartbeat else PERIOD)
    return done


def _recover(rig: _Rig) -> int:
    """Looks (paced: `_look`) until the session is ready; the looks taken. LOOKS and an assert say when it does not finish."""
    looks = 0
    while not _look(rig):
        looks += 1
        assert looks < LOOKS, f"not drivable after {LOOKS} looks: {rig.s.waiting.why}"
    return looks


def _power_back(rig: _Rig) -> float:
    """The motor power comes back: the drives answer again, the session waits for its legs (as its open does). Returns the plant s of the power."""
    _mute(rig.m, on=False)
    rig.s.waiting = Waiting(list(range(6)), "the motor power is off", FINISH, False)
    return rig.m.plant.t


def _machine(tmp_path) -> CMachine:
    m = CMachine(None, seed=SEED)
    m.boot()  # CONFIG and Enable at pose 0, the keeper's reference seeded at boot (no file yet)
    return m


def test_an_unpowered_plate_holds_through_a_power_gap_and_a_moved_one_is_placed_where_it_is_asked(tmp_path):
    """#515, #555: with the supply off the released gearbox holds the plate at rest (hw/params.py HOLD, the bench's lower bound, #297: 0.002 deg over
    the gap and its settle), and `_moved` puts it where the cranks were asked, the loop with them (what moving one crank's qpos alone did not: 1.6
    turns asked, -0.84 realised). `_moved` asserts its own landing. What the plate does after that is the plant's: a pose whose gravity torque is
    past HOLD slides while it settles (1.6 turns on one leg: well past, the helper's settle moves it by turns), where the machine may hold: the
    bound is a lower bound, so the emulator's power-gap pose is the pose the plate was placed at, not what it settles to (#515)."""
    m = _machine(tmp_path)
    before = _power_gap(m, {})
    assert np.abs(m.truth() - before).max() < math.radians(0.01), "a released plate sank in the gap"
    for dv in range(6):
        m.world.fault(dv, "lose_enable")
    for k in (1.6, -1.6, -1.6, 1.6):  # out and back each way: the plate is at pose 0 again before the next
        start = m.plant.cranks()[0].copy()
        _moved(m, {LEG: k * TURN})
        assert abs(m.plant.cranks()[0][LEG] - start[LEG] - k * TURN) < 1e-6, f"leg {LEG}: {k} turns asked"


def test_a_plate_moved_on_one_leg_during_the_power_gap_recovers_its_whole_turn_with_no_person(tmp_path):
    m = _machine(tmp_path)
    rig = _Rig(m, str(tmp_path / "last_pose.json"), _Camera(m, SEED))
    before = _power_gap(m, {LEG: MOVE})
    moved = float(m.truth()[LEG] - before[LEG])
    assert abs(moved) > 0.25 * TURN, f"the plate moved {moved / TURN:.3f} turn: not past the G474's window, so no ambiguity to recover"
    t_on = _power_back(rig)
    looks = _recover(rig)
    latency = rig.m.plant.t - t_on
    print(f"power on to drivable: {latency:.2f} plant s, {looks + 1} looks")
    named = [cfg for cfg in rig.configs if LEG in cfg]
    assert named, "the host sent no q_ref for the leg the G474 refused"
    assert abs(named[0][LEG] - m.truth()[LEG]) <= AGREE  # the q_ref is the camera's crank: the plant's moved value, within the margin
    assert LEG in rig.reboots, "the leg was not rebooted after its q_ref"
    assert rig.kinds("turn_seeded") == 1 and rig.started, "the keeper's reference was not re-seeded from the verified reads"
    assert all(np.isfinite(m.status().q)), "not every leg reads when the session is ready"
    assert latency < 10.0, f"power on to drivable took {latency:.2f} plant s"


def _until(m: CMachine, done, plant_s: float = 10.0) -> None:
    end = m.plant.t + plant_s
    while not done():
        assert m.plant.t < end, f"not within {plant_s} plant s: {m.status()}"
        m.step()


def _gap_under_a_running_session(tmp_path, moves: dict[int, float]):
    """A session that runs (its keeper's reference written), the supply switched off by the G474, the plate moved by `moves`, the supply on, and the
    Powerup's looks until the session waits. -> (the machine, the rig, the look, the reference before the gap)."""
    m = _machine(tmp_path)
    rig = _Rig(m, str(tmp_path / "last_pose.json"), _Camera(m, SEED))
    rig.s.await_turns = lambda: realreprobe.await_turns(rig.s)
    rig.s.power_step = lambda: realreprobe.power_step(rig.s)
    powerup = Powerup(SimpleNamespace(snapshot=lambda: (rig.s, None)))  # (a stand-in hub)

    def look() -> None:
        powerup.look()
        rig.s.clock.sleep(FAST_PERIOD)

    rig.keeper.housekeep()
    before = c.read_last_pose(rig.keeper.path, rig.keeper.frame())
    assert before is not None
    m.power("release")
    m.motor_power(wire.MPWR_OFF)
    _until(m, lambda: not np.isfinite(m.status().q).any())
    assert not rig.s.await_turns() and rig.s.waiting is None, "drives that are merely unpowered are no ambiguity"
    _moved(m, moves)
    for _ in range(SETTLE):
        m.step()
    rig.s.clock.sleep(3.0)  # (the switch's off dwell, FW_MPWR_DWELL_S)
    m.motor_power(wire.MPWR_ON)
    end = m.plant.t + 15.0
    while rig.s.waiting is None:
        assert m.plant.t < end, f"the running session never waited for the leg: {m.status()}"
        look()
    return m, rig, look, before


def test_a_running_session_waits_for_a_leg_the_g474_names_ambiguous_after_a_power_up_and_finds_its_turn(tmp_path):
    """#751 (REAL 12-13: `power motor on` left four legs refused, `waiting` null, and only a hub restart looked for their turns): the supply switched
    off and on under a session that runs, the plate moved past the G474's window meanwhile. The G474 boots the drives itself and names the leg; no
    open comes. The Powerup's look starts the wait, the keeper's reference stays the pose before, and the camera names the whole turn."""
    m, rig, look, before = _gap_under_a_running_session(tmp_path, {LEG: MOVE})
    assert rig.keeper.paused and rig.s.waiting.finish is None
    rig.keeper.housekeep()
    assert c.read_last_pose(rig.keeper.path, rig.keeper.frame()) == before, "the keeper wrote during the wait"
    looks = 0
    while rig.s.waiting is not None:
        look()
        looks += 1
        assert looks < 10 * LOOKS, f"not drivable: {rig.s.waiting.why}"
    assert LEG in rig.reboots and not rig.keeper.paused and rig.keeper.held is None, (rig.reboots, rig.keeper.held)
    assert rig.kinds("waiting_for_turns") == 1 and rig.kinds("turn_seeded") == 1 and not rig.started
    assert np.abs(np.asarray(m.status().q) - m.truth()).max() <= AGREE
    m.power("enable")
    _until(m, lambda: m.status().state == "on")


def test_a_leg_a_whole_turn_off_beside_a_named_one_is_not_trusted(tmp_path):
    """REAL 12-13 (legs 0, 4 named; leg 5 took a turn two off, its residue inside the window): a leg the G474 does not name reads like the pose
    before, so only the camera (or the plate IMU) tells it. The wait checks every leg once any is named, and says the way out."""
    other = (LEG + 3) % 6
    m, rig, look, _before = _gap_under_a_running_session(tmp_path, {LEG: MOVE, other: TURN})
    for _ in range(3 * LOOKS):
        look()
    assert rig.s.waiting is not None, "the session became drivable with a leg a whole turn off"
    assert abs(float(m.status().q[other] - m.truth()[other])) > 0.5 * TURN, "the G474 did not take the leg on the wrong turn: nothing tested"
    assert other in rig.s.turns.bad, (rig.s.turns.bad, rig.s.turns.unconfirmed)
    assert waiting_view(rig.s)["next"] == ["cal vision-apply"]  # pyright: ignore[reportOptionalSubscript] — the wait is asserted above


def test_no_camera_pose_means_no_whole_turn_is_named_and_the_look_waits_without_growing(tmp_path):
    """With no fresh camera pose the host names no whole turn (no CONFIG, no leg verified against it), and the wait is said, not growing."""
    m = _machine(tmp_path)
    rig = _Rig(m, str(tmp_path / "last_pose.json"), _Camera(m, SEED, on=False))
    _power_gap(m, {LEG: MOVE})
    _power_back(rig)
    per_look = []
    ready = False
    for _ in range(LOOKS):
        before = len(rig.logged)
        ready = _look(rig)
        per_look.append(len(rig.logged) - before)
        if ready:
            break
    assert rig.configs == [], "a CONFIG (q_ref) was sent with no fresh camera pose"
    assert LEG not in rig.s.turns.verified and LEG not in rig.s.turns.applied, "the leg was relabelled with no camera"
    if not ready:
        assert rig.s.waiting.why, "a session that waits must say why"
        # the wait's words settle after the legs read again; once steady, each look writes the same (no growth)
        steady = per_look[LOOKS // 2 :]
        assert steady == [steady[0]] * len(steady), f"the wait's log grows across looks: {per_look}"


def test_a_camera_that_disagrees_with_the_encoder_refuses_the_whole_turn(tmp_path):
    m = _machine(tmp_path)
    bias = np.zeros(6)
    bias[LEG] = math.radians(2.0)  # past AGREE (0.91 deg): the camera and the encoder do not agree on the leg
    path = str(tmp_path / "last_pose.json")
    rig = _Rig(m, path, _Camera(m, SEED, bias=bias))
    _power_gap(m, {LEG: MOVE})
    _power_back(rig)
    with open(path) as f:
        held = f.read()  # the keeper's reference before the look
    assert not any(_look(rig) for _ in range(LOOKS)), "a leg whose camera disagrees is not drivable"
    assert all(LEG not in cfg for cfg in rig.configs), "a q_ref was named for the leg the camera disagrees about"
    assert LEG in rig.s.turns.refused or LEG in rig.s.turns.bad, "the leg is not refused"
    assert rig.kinds("turn_seeded") == 0
    with open(path) as f:
        assert f.read() == held, "a refused whole turn must not move the keeper's reference"
    assert c.read_last_pose(path, rig.keeper.frame()) is not None


def test_a_leg_read_a_whole_turn_off_is_never_drivable(tmp_path):
    """#508, the invariant: a session is drivable only when every leg reads where the plate is (within AGREE of the camera's crank). The G474 can
    take a leg's whole turn wrong without naming it (a plate moved k whole turns reads as a small move: the residue is the same), so the leg the
    camera does not match is refused and the session waits on it; it is never driven."""
    m = _machine(tmp_path)
    rig = _Rig(m, str(tmp_path / "last_pose.json"), _Camera(m, SEED))
    _power_gap(m, {LEG: 1.6 * TURN})
    _power_back(rig)
    ready = any(_look(rig) for _ in range(LOOKS))
    if ready:
        off = np.abs(np.asarray(m.status().q, float) - m.truth())
        assert np.all(off <= AGREE), f"drivable with a leg {np.degrees(off.max()):.2f} deg off the plate"
    else:
        assert LEG in rig.s.turns.refused or LEG in rig.s.turns.bad, rig.s.waiting.why


def test_a_camera_half_a_turn_off_on_the_moved_leg_is_refused_not_placed_on_the_other_turn(tmp_path):
    m = _machine(tmp_path)
    bias = np.zeros(6)
    bias[LEG] = TURN / 2  # the camera names the neighbouring turn: a whole turn from the residue's nearest turn
    rig = _Rig(m, str(tmp_path / "last_pose.json"), _Camera(m, SEED, bias=bias))
    _power_gap(m, {LEG: MOVE})
    _power_back(rig)
    assert not any(_look(rig) for _ in range(LOOKS)), "a camera a half turn off is not drivable"
    assert all(LEG not in cfg for cfg in rig.configs), "a q_ref was named on the neighbouring turn"
    assert LEG in rig.s.turns.refused or LEG in rig.s.turns.bad, "the leg is not refused"


@pytest.mark.parametrize("gap", [GAP, 3 * GAP])
def test_the_same_turn_is_recovered_after_a_short_and_a_long_power_gap(tmp_path, gap):
    """The decision takes no time (no file age, no gap length): a longer unpowered gap names the same turn from the same camera."""
    m = _machine(tmp_path)
    rig = _Rig(m, str(tmp_path / "last_pose.json"), _Camera(m, SEED))
    _power_gap(m, {LEG: MOVE}, gap=gap)
    _power_back(rig)
    _recover(rig)
    named = [cfg for cfg in rig.configs if LEG in cfg]
    assert named and abs(named[0][LEG] - m.truth()[LEG]) <= AGREE


def test_three_legs_moved_the_fault_text_names_what_fits_and_the_host_refuses_the_rest(tmp_path):
    """The bench's evidence (legs 0, 1, 4 ambiguous after a gap): the G474's fault holds 192 bytes, so a leg whose message does not fit is not named.
    The host never drives a leg the camera does not stand behind: a session with one is not ready, and a ready one reads every leg where the plate is."""
    moves = {0: MOVE, 1: -MOVE, 4: MOVE}
    m = _machine(tmp_path)
    rig = _Rig(m, str(tmp_path / "last_pose.json"), _Camera(m, SEED))
    _power_gap(m, moves)
    _power_back(rig)
    ready = any(_look(rig) for _ in range(LOOKS))
    if ready:
        off = np.abs(np.asarray(m.status().q, float) - m.truth())
        assert np.all(off <= AGREE), f"drivable with a leg {np.degrees(off.max()):.2f} deg off the plate"
    else:
        assert rig.s.waiting is not None and rig.s.waiting.why, "a session that is not ready must say why"


def _still(m) -> None:
    """A power gap with the plate still: gravity off, so no leg moves and every leg reads back where it was (the residue is the same)."""
    g = m.plant.m.opt.gravity.copy()
    m.plant.m.opt.gravity[:] = 0
    try:
        _power_gap(m, {})
    finally:
        m.plant.m.opt.gravity[:] = g


def _unconfirmed_named(why: str, leg: int) -> bool:
    """Whether the wait names `leg` as having no fresh camera pose: one line per reason, naming its legs (#913)."""
    return any(str(leg) in legs.split(", ") for legs in re.findall(r"legs? ([0-9, ]+): no fresh camera pose", why))


def test_a_silent_leg_that_reads_a_whole_turn_off_with_no_camera_is_named_and_not_drivable(tmp_path):
    """#514: the G474 takes a silent leg's residue as its own turn when the plate moved about a whole turn (1.1 turns aliases to 0.1, inside the
    window: the read is one turn off, unnamed; 1.6 aliases to 0.6, outside it: the leg is named ambiguous, the test above it). The move is the exact
    crank angle (`_moved`, #555): the helper that moved one qpos realised -0.84 for 1.6 asked, which aliased inside the window by accident. With no fresh camera pose the host cannot confirm that turn, so the wait names the leg."""
    m = _machine(tmp_path)
    rig = _Rig(m, str(tmp_path / "last_pose.json"), _Camera(m, SEED, on=False))
    _power_gap(m, {LEG: 1.1 * TURN})
    _power_back(rig)
    ready = any(_look(rig) for _ in range(LOOKS))
    off = float(m.status().q[LEG] - m.truth()[LEG]) / TURN
    assert abs(abs(off) - 1.0) < 0.05, f"precondition: the leg reads {off:+.3f} turn off the plate (the silent alias)"
    assert not ready, "a session with a leg one whole turn off and no camera pose to confirm it is drivable"
    assert _unconfirmed_named(rig.s.waiting.why, LEG), rig.s.waiting.why


def test_a_leg_read_again_with_no_camera_is_confirmed_by_the_first_fresh_pose(tmp_path):
    m = _machine(tmp_path)
    cam = _Camera(m, SEED, on=False)
    rig = _Rig(m, str(tmp_path / "last_pose.json"), cam)
    _still(m)
    _power_back(rig)
    assert not any(_look(rig) for _ in range(10)), "a leg read again with no camera pose: the session is not drivable"
    assert _unconfirmed_named(rig.s.waiting.why, LEG), rig.s.waiting.why
    cam.on = True
    _recover(rig)  # the first fresh pose agrees with every read: the legs are verified, the session is ready
    assert np.all(np.abs(np.asarray(m.status().q, float) - m.truth()) <= AGREE)


def test_a_leg_read_a_whole_turn_off_is_refused_by_the_first_fresh_pose(tmp_path):
    m = _machine(tmp_path)
    cam = _Camera(m, SEED, on=False)
    rig = _Rig(m, str(tmp_path / "last_pose.json"), cam)
    _power_gap(m, {LEG: 1.6 * TURN})
    _power_back(rig)
    assert not any(_look(rig) for _ in range(5))
    assert _unconfirmed_named(rig.s.waiting.why, LEG), rig.s.waiting.why
    cam.on = True
    assert not any(_look(rig) for _ in range(LOOKS)), "a leg the camera puts a whole turn away is not drivable"
    assert LEG in rig.s.turns.bad, "the first fresh pose does not refuse the leg read a whole turn off"


def test_a_landing_zero_at_home_confirms_the_reads_with_no_camera(tmp_path, monkeypatch):
    """The landing way-out (host/calrun/calwrites.py platform_zero): Stop is let through while the session waits, then a landing zero confirms
    the reads (the plate is at home) and the session is ready. The zero write itself is the stand-in's (its checks are the re-zero's own)."""
    from types import SimpleNamespace

    from host.calrun import calwrites

    m = _machine(tmp_path)
    rig = _Rig(m, str(tmp_path / "last_pose.json"), _Camera(m, SEED, on=False))
    _still(m)
    _power_back(rig)
    assert not any(_look(rig) for _ in range(5))
    m.power("stop")  # the zero's precondition (off or stopped); Session.power_rules never refuses a Stop while waiting
    seen: dict = {}

    def zero(s, legs, truth_deg, expect_rev, keep_fraction, source, lock_timeout, origin=None, stops=None, epoch=None, publish_hook=None):
        seen["source"], seen["legs"] = source, list(legs)
        assert publish_hook is not None, "a landing passes its confirm to the re-zero's publish"
        publish_hook()  # the publish: the re-zero's own hook (rezero.rezero publish_hook), where the confirm happens
        return {"turns": [0] * 6, "rev": 1}

    monkeypatch.setattr(calwrites, "zero_from_truth", zero)
    calwrites.platform_zero(SimpleNamespace(stops=None, session=rig.s), {"source": "landing", "legs": "all"}, origin={"page": 0})
    assert seen == {"source": "landing", "legs": list(range(6))}
    _recover(rig)
    assert np.all(np.isfinite(m.status().q))


def test_an_emulator_session_with_no_camera_keeps_the_keeper_judgment(tmp_path):
    """The discriminator's other side: an emulator has no bench plate to check a whole turn against (its camera is not evidence), so with no camera
    the read-again leg is judged by the keeper as before, and the session becomes ready."""
    m = _machine(tmp_path)
    rig = _Rig(m, str(tmp_path / "last_pose.json"), _Camera(m, SEED, on=False))
    rig.s.emulator = object()
    _still(m)
    _power_back(rig)
    _recover(rig)
    assert rig.s.turns.verified == set() and rig.kinds("turn_refused") == 0
