"""#514, #913: the G474 emulator with no camera (or none fresh): a silent leg read a whole turn off is named and never drivable, and the first fresh pose confirms or refuses it.
The rig is tests/realturn_box.py."""

from __future__ import annotations

import re

import numpy as np

from host.link.calmodel import TURN
from host.served import realturn
from tests.realturn_box import (
    FRACTION,
    LEG,
    LOOKS,
    SEED,
    PlantCamera,
    Rig,
    boot_machine,
    brake,
    look_once,
    power_back,
    power_gap,
    recover_turn,
)


def _still(m) -> None:
    """A power gap with the plate still: gravity off, so no leg moves and every leg reads back where it was (the residue is the same)."""
    g = m.plant.m.opt.gravity.copy()
    m.plant.m.opt.gravity[:] = 0
    try:
        power_gap(m, {})
    finally:
        m.plant.m.opt.gravity[:] = g


def _unconfirmed_named(why: str, leg: int) -> bool:
    """Whether the wait names `leg` as having no fresh camera pose: one line per reason, naming its legs (#913)."""
    return any(str(leg) in legs.split(", ") for legs in re.findall(r"legs? ([0-9, ]+): no fresh camera pose", why))


def test_a_silent_leg_that_reads_a_whole_turn_off_with_no_camera_is_named_and_not_drivable(tmp_path):
    """#514: the G474 takes a silent leg's residue as its own turn when the plate moved about a whole turn (1.1 turns aliases to 0.1, inside the
    window: the read is one turn off, unnamed; 1.6 aliases to 0.6, outside it: the leg is named ambiguous, the test above it). The move is the exact
    crank angle (`move_plate`, #555): the helper that moved one qpos realised -0.84 for 1.6 asked, which aliased inside the window by accident. With no fresh camera pose the host cannot confirm that turn, so the wait names the leg."""
    m = boot_machine(tmp_path)
    rig = Rig(m, str(tmp_path / "last_pose.json"), PlantCamera(m, SEED, on=False))
    power_gap(m, {LEG: 1.1 * TURN})
    power_back(rig)
    ready = any(look_once(rig) for _ in range(LOOKS))
    off = float(m.status().q[LEG] - m.truth()[LEG]) / TURN
    assert abs(abs(off) - 1.0) < 0.05, f"precondition: the leg reads {off:+.3f} turn off the plate (the silent alias)"
    assert not ready, "a session with a leg one whole turn off and no camera pose to confirm it is drivable"
    assert _unconfirmed_named(rig.s.waiting.why, LEG), rig.s.waiting.why


def test_a_leg_read_again_with_no_camera_is_confirmed_by_the_first_fresh_pose(tmp_path):
    m = boot_machine(tmp_path)
    cam = PlantCamera(m, SEED, on=False)
    rig = Rig(m, str(tmp_path / "last_pose.json"), cam)
    _still(m)
    power_back(rig)
    assert not any(look_once(rig) for _ in range(10)), (
        "a leg read again with no camera pose: the session is not drivable"
    )
    assert _unconfirmed_named(rig.s.waiting.why, LEG), rig.s.waiting.why
    cam.on = True
    recover_turn(rig)  # the first fresh pose agrees with every read: the legs are verified, the session is ready
    assert np.all(np.abs(np.asarray(m.status().q, float) - m.truth()) <= FRACTION)


def test_the_named_legs_take_the_camera_whole_turn_at_the_first_fresh_pose_and_an_unnamed_whole_turn_waits(tmp_path):
    """With no camera the named legs are held (their whole turns are not guessed). The first fresh camera pose names each one's whole turn: the G474
    takes a q_ref within half a turn of the camera and the leg is rebooted on it. A leg the G474 does not name that reads a whole turn off (LEG here)
    stays unconfirmed and the session keeps waiting: only a camera apply (ORIGIN) relabels it."""
    m = boot_machine(tmp_path)
    cam = PlantCamera(m, SEED, on=False)
    rig = Rig(m, str(tmp_path / "last_pose.json"), cam)
    power_gap(m, {LEG: 1.6 * TURN})
    power_back(rig)
    assert not any(look_once(rig) for _ in range(5))
    assert _unconfirmed_named(rig.s.waiting.why, LEG), rig.s.waiting.why
    named = sorted(realturn.named_legs(m))
    assert named, "the G474 names no leg: nothing to relabel from the camera"
    cam.on = True
    for _ in range(LOOKS):
        look_once(rig)
    for leg in named:
        sent = [float(cfg[leg]) for cfg in rig.configs if leg in cfg]
        assert sent and abs(sent[0] - float(m.truth()[leg])) < TURN / 2, (leg, sent, float(m.truth()[leg]))
        assert leg in rig.reboots, (leg, rig.reboots)
    assert LEG in rig.s.turns.bad and rig.s.waiting is not None, (rig.s.turns.bad, rig.s.waiting and rig.s.waiting.why)


def test_stop_without_camera_does_not_confirm_the_reads(tmp_path):
    """Stopping while the camera is unavailable cannot confirm the whole-turn reference."""
    m = boot_machine(tmp_path)
    cam = PlantCamera(m, SEED, on=False)
    rig = Rig(m, str(tmp_path / "last_pose.json"), cam)
    _still(m)
    power_back(rig)
    assert not any(look_once(rig) for _ in range(5))
    brake(m)  # (the reprobe may have released the machine off: off has nothing to brake, fw_power.c stop_from)
    assert not any(look_once(rig) for _ in range(5))
    assert _unconfirmed_named(rig.s.waiting.why, LEG)
    cam.on = True
    recover_turn(rig)
    assert np.all(np.isfinite(m.status().q))


def test_an_emulator_session_with_no_camera_keeps_the_keeper_judgment(tmp_path):
    """The discriminator's other side: an emulator has no bench plate to check a whole turn against (its camera is not evidence), so with no camera
    the read-again leg is judged by the keeper as before, and the session becomes ready."""
    m = boot_machine(tmp_path)
    rig = Rig(m, str(tmp_path / "last_pose.json"), PlantCamera(m, SEED, on=False))
    rig.s.emulator = object()
    _still(m)
    power_back(rig)
    recover_turn(rig)
    assert rig.s.turns.verified == set() and rig.kinds("turn_refused") == 0
