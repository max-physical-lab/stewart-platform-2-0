"""#508: a G474 whose plate moved more than a quarter turn on one leg while its motor power was off recovers that leg's whole turn with no person.
The G474 is the in-process emulation (host/emu/cmachine.py: the C firmware on the MuJoCo plant); the look is the real one (host/served/
realreprobe.py `reprobe`, `power_step`; the whole turn is host/served/realturn.py). The session is a stand-in with the parts the look reads: its
keeper is the real one, the camera is the plant's crank in the G474 frame plus a still's noise (or absent, or biased), and no link is involved.
Needs the built assets (`npm run assets`). Measured: the power on to drivable (plant s), and that the wait's
log and CPU do not grow across looks."""

from __future__ import annotations

import math
from pathlib import Path
from types import SimpleNamespace

import numpy as np
import pytest

from host.emu.cmachine import CMachine
from host.link import wire
from host.link.calmodel import TURN
from host.safety import continuity as c
from host.served import realreprobe
from host.served.realpowerup import FAST_PERIOD, Powerup
from host.served.realturn import waiting_view
from tests.realturn_box import (
    FRACTION,
    GAP,
    LEG,
    LOOKS,
    MOVE,
    SEED,
    SETTLE,
    PlantCamera,
    Rig,
    boot_machine,
    look_once,
    move_plate,
    power_back,
    power_gap,
    recover_turn,
)


def test_an_unpowered_plate_holds_through_a_power_gap_and_a_moved_one_is_placed_where_it_is_asked(tmp_path):
    """#515, #555: with the supply off the released gearbox holds the plate at rest (hw/params.py HOLD, the bench's lower bound, #297: 0.002 deg over
    the gap and its settle), and `move_plate` puts it where the cranks were asked, the loop with them (what moving one crank's qpos alone did not: 1.6
    turns asked, -0.84 realised). `move_plate` asserts its own landing. What the plate does after that is the plant's: a pose whose gravity torque is
    past HOLD slides while it settles (1.6 turns on one leg: well past, the helper's settle moves it by turns), where the machine may hold: the
    bound is a lower bound, so the emulator's power-gap pose is the pose the plate was placed at, not what it settles to (#515)."""
    m = boot_machine(tmp_path)
    before = power_gap(m, {})
    assert np.abs(m.truth() - before).max() < math.radians(0.01), "a released plate sank in the gap"
    for dv in range(6):
        m.world.fault(dv, "lose_enable")
    for k in (1.6, -1.6, -1.6, 1.6):  # out and back each way: the plate is at pose 0 again before the next
        start = m.plant.cranks()[0].copy()
        move_plate(m, {LEG: k * TURN})
        assert abs(m.plant.cranks()[0][LEG] - start[LEG] - k * TURN) < 1e-6, f"leg {LEG}: {k} turns asked"


def test_a_plate_moved_on_one_leg_during_the_power_gap_recovers_its_whole_turn_with_no_person(tmp_path):
    m = boot_machine(tmp_path)
    rig = Rig(m, str(tmp_path / "last_pose.json"), PlantCamera(m, SEED))
    before = power_gap(m, {LEG: MOVE})
    moved = float(m.truth()[LEG] - before[LEG])
    assert abs(moved) > 0.25 * TURN, (
        f"the plate moved {moved / TURN:.3f} turn: not past the G474's window, so no ambiguity to recover"
    )
    t_on = power_back(rig)
    looks = recover_turn(rig)
    latency = rig.m.plant.t - t_on
    print(f"power on to drivable: {latency:.2f} plant s, {looks + 1} looks")
    named = [cfg for cfg in rig.configs if LEG in cfg]
    assert named, "the host sent no q_ref for the leg the G474 refused"
    assert (
        abs(named[0][LEG] - m.truth()[LEG]) <= FRACTION
    )  # the q_ref is the camera's whole turn with the encoder's fraction: the plant's moved value, within the fraction's rounding
    assert LEG in rig.reboots, "the leg was not rebooted after its q_ref"
    assert rig.kinds("turn_seeded") == 1 and rig.started, (
        "the keeper's reference was not re-seeded from the verified reads"
    )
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
    m = boot_machine(tmp_path)
    rig = Rig(m, str(tmp_path / "last_pose.json"), PlantCamera(m, SEED))
    rig.s.await_turns = lambda: realreprobe.await_turns(rig.s)
    rig.s.power_step = lambda: realreprobe.power_step(rig.s)
    powerup = Powerup(
        SimpleNamespace(snapshot=lambda: (rig.s, None), vision=None)
    )  # (a stand-in hub: no vision, no host apply)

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
    move_plate(m, moves)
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
    assert np.abs(np.asarray(m.status().q) - m.truth()).max() <= FRACTION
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
    assert abs(float(m.status().q[other] - m.truth()[other])) > 0.5 * TURN, (
        "the G474 did not take the leg on the wrong turn: nothing tested"
    )
    assert other in rig.s.turns.bad, (rig.s.turns.bad, rig.s.turns.unconfirmed)
    assert waiting_view(rig.s)["next"] == ["cal vision-apply"]  # pyright: ignore[reportOptionalSubscript] — the wait is asserted above


def test_no_camera_pose_means_no_whole_turn_is_named_and_the_look_waits_without_growing(tmp_path):
    """With no fresh camera pose the host names no whole turn (no CONFIG, no leg verified against it), and the wait is said, not growing."""
    m = boot_machine(tmp_path)
    rig = Rig(m, str(tmp_path / "last_pose.json"), PlantCamera(m, SEED, on=False))
    power_gap(m, {LEG: MOVE})
    power_back(rig)
    per_look = []
    ready = False
    for _ in range(LOOKS):
        before = len(rig.logged)
        ready = look_once(rig)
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


def test_a_camera_two_degrees_off_the_encoder_still_relabels_the_leg_and_the_session_is_drivable(tmp_path):
    """The camera is the absolute authority: a 2° gap between it and the encoder is not a gate. The leg is relabelled on the camera's whole turn with
    the encoder's fraction, and the session is drivable once every leg reads."""
    m = boot_machine(tmp_path)
    bias = np.zeros(6)
    bias[LEG] = math.radians(2.0)
    rig = Rig(m, str(tmp_path / "last_pose.json"), PlantCamera(m, SEED, bias=bias))
    power_gap(m, {LEG: MOVE})
    power_back(rig)
    recover_turn(rig)
    named = [cfg for cfg in rig.configs if LEG in cfg]
    assert named, "the host sent no q_ref for the leg the G474 refused"
    assert LEG in rig.reboots and rig.s.waiting is None, rig.s.waiting
    assert rig.kinds("turn_seeded") == 1


@pytest.mark.parametrize("off, asks", [(0.0, 1), (0.35, 2)])
def test_a_leg_with_no_angle_on_file_is_measured_from_the_cameras_and_finds_its_turn(tmp_path, off, asks):
    """#1904: no last pose, so the G474's Δ is from an angle the host does not know. The camera's crank is the next reference: the G474 takes the
    turn nearest it, or, with the camera `off` turns from the shaft (past its window), refuses once more with a Δ from an angle the host knows."""
    m = boot_machine(tmp_path)
    bias = np.zeros(6)
    bias[LEG] = off * TURN
    rig = Rig(m, str(tmp_path / "last_pose.json"), PlantCamera(m, SEED, bias=bias))
    power_gap(m, {LEG: MOVE})
    Path(rig.keeper.path).unlink()
    power_back(rig)
    recover_turn(rig)
    assert len([cfg for cfg in rig.configs if LEG in cfg]) == asks
    assert rig.reboots.count(LEG) == 1 + asks  # (the first boot is what names the leg ambiguous)
    assert np.abs(np.asarray(m.status().q, float) - m.truth()).max() <= FRACTION, "a leg is not where the plate is"


def test_a_leg_read_a_whole_turn_off_is_never_drivable(tmp_path):
    """#508, the invariant: a session is drivable only when every leg reads on the whole turn the plate is on (within half a turn of the camera's crank). The G474 can
    take a leg's whole turn wrong without naming it (a plate moved k whole turns reads as a small move: the residue is the same), so a leg the
    camera does not match is refused and the session waits on it; it is never driven. The plate slides as it settles, by turns and not the same on
    each platform (see the power-gap test above), so the leg named is judged by what the plate did, not by the leg first moved."""
    m = boot_machine(tmp_path)
    rig = Rig(m, str(tmp_path / "last_pose.json"), PlantCamera(m, SEED))
    power_gap(m, {LEG: 1.6 * TURN})
    power_back(rig)
    ready = any(look_once(rig) for _ in range(LOOKS))
    off = np.abs(np.asarray(m.status().q, float) - m.truth())
    if ready:
        assert np.all(off < TURN / 2), f"drivable with a leg {np.degrees(off.max()):.2f} deg off the plate"
    else:
        named = set(rig.s.turns.refused) | set(rig.s.turns.bad)
        assert named, rig.s.waiting.why
        assert all(off[leg] > TURN / 2 for leg in rig.s.turns.bad), (
            f"{rig.s.turns.bad}: read {np.degrees(off).round(2)} deg off the plate"
        )


def test_the_camera_names_the_whole_turn_even_when_it_is_a_half_turn_from_the_encoders_residue(tmp_path):
    """A camera's whole turn is the answer whatever the encoder says: the encoder cannot tell the camera's half-turn error, so the leg goes on the
    camera's turn (a camera wrong by a whole turn is not detected by the encoders: the apply's zero record keeps the residual)."""
    m = boot_machine(tmp_path)
    bias = np.zeros(6)
    bias[LEG] = TURN / 2
    rig = Rig(m, str(tmp_path / "last_pose.json"), PlantCamera(m, SEED, bias=bias))
    power_gap(m, {LEG: MOVE})
    power_back(rig)
    recover_turn(rig)
    named = [cfg for cfg in rig.configs if LEG in cfg]
    assert named and LEG in rig.reboots, "the leg was not relabelled from the camera"


@pytest.mark.parametrize("gap", [GAP, 3 * GAP])
def test_the_same_turn_is_recovered_after_a_short_and_a_long_power_gap(tmp_path, gap):
    """The decision takes no time (no file age, no gap length): a longer unpowered gap names the same turn from the same camera."""
    m = boot_machine(tmp_path)
    rig = Rig(m, str(tmp_path / "last_pose.json"), PlantCamera(m, SEED))
    power_gap(m, {LEG: MOVE}, gap=gap)
    power_back(rig)
    recover_turn(rig)
    named = [cfg for cfg in rig.configs if LEG in cfg]
    assert named and abs(named[0][LEG] - m.truth()[LEG]) <= FRACTION


def test_three_legs_moved_the_fault_text_names_what_fits_and_the_host_refuses_the_rest(tmp_path):
    """The bench's evidence (legs 0, 1, 4 ambiguous after a gap): the G474's fault holds 192 bytes, so a leg whose message does not fit is not named.
    The host never drives a leg the camera does not stand behind: a session with one is not ready, and a ready one reads every leg where the plate is."""
    moves = {0: MOVE, 1: -MOVE, 4: MOVE}
    m = boot_machine(tmp_path)
    rig = Rig(m, str(tmp_path / "last_pose.json"), PlantCamera(m, SEED))
    power_gap(m, moves)
    power_back(rig)
    ready = any(look_once(rig) for _ in range(LOOKS))
    if ready:
        off = np.abs(np.asarray(m.status().q, float) - m.truth())
        assert np.all(off < TURN / 2), f"drivable with a leg {np.degrees(off.max()):.2f} deg off the plate"
    else:
        assert rig.s.waiting is not None and rig.s.waiting.why, "a session that is not ready must say why"
