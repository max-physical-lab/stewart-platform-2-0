"""#514, #913: the G474 emulator with no camera (or none fresh): a silent leg read a whole turn off is named and never drivable, and the first fresh pose confirms or refuses it.
The rig is tests/realturn_box.py."""

from __future__ import annotations

import re
from types import SimpleNamespace

import numpy as np

from host.link.calmodel import TURN
from host.safety.turnres import AGREE
from tests.realturn_box import (
    LEG,
    LOOKS,
    SEED,
    PlantCamera,
    Rig,
    boot_machine,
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
    assert np.all(np.abs(np.asarray(m.status().q, float) - m.truth()) <= AGREE)


def test_a_leg_read_a_whole_turn_off_is_refused_by_the_first_fresh_pose(tmp_path):
    m = boot_machine(tmp_path)
    cam = PlantCamera(m, SEED, on=False)
    rig = Rig(m, str(tmp_path / "last_pose.json"), cam)
    power_gap(m, {LEG: 1.6 * TURN})
    power_back(rig)
    assert not any(look_once(rig) for _ in range(5))
    assert _unconfirmed_named(rig.s.waiting.why, LEG), rig.s.waiting.why
    cam.on = True
    assert not any(look_once(rig) for _ in range(LOOKS)), "a leg the camera puts a whole turn away is not drivable"
    assert LEG in rig.s.turns.bad, "the first fresh pose does not refuse the leg read a whole turn off"


def test_a_landing_zero_at_home_confirms_the_reads_with_no_camera(tmp_path, monkeypatch):
    """The landing way-out (host/calrun/calwrites.py platform_zero): Stop is let through while the session waits, then a landing zero confirms
    the reads (the plate is at home) and the session is ready. The zero write itself is the stand-in's (its checks are the re-zero's own)."""

    from host.calrun import calwrites

    m = boot_machine(tmp_path)
    rig = Rig(m, str(tmp_path / "last_pose.json"), PlantCamera(m, SEED, on=False))
    _still(m)
    power_back(rig)
    assert not any(look_once(rig) for _ in range(5))
    m.power("stop")  # the zero's precondition (off or stopped); Session.power_rules never refuses a Stop while waiting
    seen: dict = {}

    def zero(
        s,
        legs,
        truth_deg,
        expect_rev,
        keep_fraction,
        source,
        lock_timeout,
        origin=None,
        stops=None,
        epoch=None,
        publish_hook=None,
    ):
        seen["source"], seen["legs"] = source, list(legs)
        assert publish_hook is not None, "a landing passes its confirm to the re-zero's publish"
        publish_hook()  # the publish: the re-zero's own hook (rezero.rezero publish_hook), where the confirm happens
        return {"turns": [0] * 6, "rev": 1}

    monkeypatch.setattr(calwrites, "zero_from_truth", zero)
    calwrites.platform_zero(
        SimpleNamespace(stops=None, session=rig.s), {"source": "landing", "legs": "all"}, origin={"page": 0}
    )
    assert seen == {"source": "landing", "legs": list(range(6))}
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
