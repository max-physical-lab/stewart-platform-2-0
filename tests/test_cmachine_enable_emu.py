"""#343: CMachine.power("enable") runs the same Enable gate as RealMachine.power: the whole-turn check (host/safety/lastpose.py Keeper, built on the
machine, which sets `enable_check`) and the hold (`hold_enable`). CMachine._boot's own Enable goes through that gate too: with no reference on
disk the boot's reads are the truth (the fixture holds pose 0), so the boot seeds one; a reference that exists is judged, never overwritten."""

import os

import pytest

from host.emu.cmachine import CMachine
from host.link.calmodel import TURN
from host.safety import continuity as c
from host.safety.lastpose import Keeper


def _frame(m: CMachine) -> c.Frame:
    return {"sign": list(m.calib.sign), "turns": list(m.calib.turns), "cal_rev": m.calib.rev}


def _gate(m: CMachine, path: str) -> Keeper:
    k = Keeper(m, path)  # the hubs' construction: sets m.enable_check
    m.attach_gate(k)  # the boot's seed
    return k


def test_a_held_enable_is_refused_before_the_power_frame():
    m = CMachine(None, seed=3, booted=False)
    m.configure()
    m.hold_enable = "cal_pending: test hold"
    with pytest.raises(ValueError, match="enable: cal_pending: test hold"):
        m.power("enable")
    assert m.status().state == "off"  # refused before the firmware: the drives never turned on


def test_a_one_turn_relabel_at_enable_is_refused_by_the_whole_turn_gate(tmp_path):
    m = CMachine(None, seed=2, booted=False)
    m.configure()
    path = str(tmp_path / "last_pose.json")
    stale = list(m.status().q)
    stale[2] += TURN  # the reference says leg 2 is a whole turn from where the G474 now reads it
    c.write_last_pose(path, stale, _frame(m), 1, 0.0)
    _gate(m, path)
    with pytest.raises(ValueError, match="continuity leg 2 k="):
        m.power("enable")
    assert m.status().state == "off"


def test_the_boot_seeds_a_missing_reference_from_its_reads_and_enables(tmp_path):
    path = str(tmp_path / "last_pose.json")
    m = CMachine(None, seed=1)
    _gate(m, path)
    st = m.status()  # the first call that needs the firmware: boots (CONFIG, the boot's Enable through the gate)
    assert st.state == "on"
    ref = c.read_last_pose(path, _frame(m))
    assert ref is not None and len(ref.q) == 6  # the boot read is the reference from now on


def test_the_boot_judges_an_existing_reference_and_does_not_overwrite_it(tmp_path):
    seeded = str(tmp_path / "seeded.json")
    m0 = CMachine(None, seed=1)
    _gate(m0, seeded)
    m0.status()  # boots on, seeding the reference from its reads
    ref = c.read_last_pose(seeded, _frame(m0))
    assert ref is not None
    stale = list(ref.q)
    stale[0] += TURN  # the same machine (seed 1) with a reference a whole turn away on leg 0
    path = str(tmp_path / "stale.json")
    c.write_last_pose(path, stale, _frame(m0), 1, 0.0)
    assert os.path.exists(path)

    m = CMachine(None, seed=1)  # the same machine again: the same CONFIG frame, the reference is an earlier run's
    _gate(m, path)
    with pytest.raises(ValueError, match="continuity leg 0 k="):
        m.status()  # the boot's Enable is judged against the stale reference, and refused
    kept = c.read_last_pose(path)
    assert kept is not None and kept.q[0] == pytest.approx(stale[0])  # the reference is not overwritten by the boot
