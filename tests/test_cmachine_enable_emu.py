"""#343: CMachine.power("enable") runs the same Enable gate as RealMachine.power: the whole-turn check (host/safety/lastpose.py Keeper, built on the
machine, which sets `enable_check`) and the hold (`hold_enable`). CMachine._boot's own Enable goes through that gate too: with no reference on
disk the boot's reads are the truth (the fixture holds pose 0), so the boot seeds one; a reference that exists is judged, never overwritten."""

import os
from dataclasses import replace

import numpy as np
import pytest

from evals import montecarlo as mc
from host.emu.cmachine import CMachine
from host.link.calmodel import TURN
from host.machine.machine import check_enable
from host.safety import continuity as c
from host.safety.lastpose import Keeper
from host.session.siminproc import assemble
from hw.camera import CameraSpec

LEG = 2


def _frame(m: CMachine) -> c.Frame:
    return {"sign": list(m.calib.sign), "turns": list(m.calib.turns), "cal_rev": m.calib.rev}


def _off_by_one_turn(monkeypatch) -> None:
    """Every simulated machine's CONFIG counts leg LEG's homing turn one too many: where the machine stands is a whole turn from what the
    G474 reads (the #308 count, taken before the backlash offset existed, was such a count)."""
    good = CMachine.config_calib

    def calib(self):
        cal = good(self)
        turns = list(cal.turns)
        turns[LEG] += 1
        return replace(cal, turns=tuple(turns))

    monkeypatch.setattr(CMachine, "config_calib", calib)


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
    check_enable(m)  # #1559: a turn doubt is motion-only: the whole-turn check sets the hold, and Enable is not refused
    assert "continuity leg 2 k=" in (m.hold_enable or "")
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
    m.status()  # the boot's Enable is judged against the stale reference: a turn doubt is motion-only (#1559), held, not refused
    assert "continuity leg 0 k=" in (m.hold_enable or "")
    kept = c.read_last_pose(path)
    assert kept is not None and kept.q[0] == pytest.approx(stale[0])  # the reference is not overwritten by the boot


def test_a_trial_machine_holds_enable_on_a_turn_disagreement(monkeypatch):
    """#343: the machine every trial runs (host/session/siminproc.py assemble) is behind the real machine's Enable gate, its reference the
    truth where it stands (not the reads the boot just took, which carry the firmware's turn): a turn disagreement is held."""
    _off_by_one_turn(monkeypatch)
    sim = assemble(np.random.default_rng(0), usb=False)
    sim.machine.status()  # the first call that needs the firmware: the boot's Enable, not refused (#1559: motion-only), held
    assert f"continuity leg {LEG} k=+1" in (sim.machine.hold_enable or "")
    assert sim.machine.hold_enable is not None


def test_a_trial_machine_with_no_disagreement_boots_on_through_the_gate():
    sim = assemble(
        np.random.default_rng(1), usb=False, level=(1.5, -1.0)
    )  # (a hidden mis-level moves the reads, not the turn)
    m = sim.machine
    assert m.status().state == "on"
    assert m.gate is not None
    ref = c.read_last_pose(m.gate.path, _frame(m))
    assert (
        ref is not None and np.abs(np.array(ref.q) - m.truth()).max() < TURN / 4
    )  # the reference is where the machine stood (it has settled since)


def test_the_sweep_scores_a_held_boot_as_refused_not_as_an_exception(monkeypatch):
    _off_by_one_turn(monkeypatch)
    case = {"kind": "offset", "angle": 0.0, "level": [0.0, 0.0], "xy": [10.0, 0.0]}
    t = mc.trial((0, case, "golf", CameraSpec()))
    # #1559: a turn doubt is motion-only, so Enable is not refused; the motion gate refuses the trial's first move (the eval path applies it)
    assert t["refused"] is not None and "turn_doubt: continuity" in t["refused"]
    assert t["settle"] is None and not t["lost"]  # never flown: neither a success nor a lost ball
    s = mc.result(1, 0, "", "", [t])["summary"]["offset"]
    assert (s["n"], s["ok"], s["lost"], s["refused"]) == (1, 0, 0, 1)
