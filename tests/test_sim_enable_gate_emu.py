"""#346: the SIM hub's Enable goes through the same whole-turn gate as the REAL hub's (host/safety/lastpose.py Keeper, built by
Session.opened for every hub). Opened the way the hub opens its machine (host/served/realbuild.py -> Session.opened), a one-turn relabel
of a leg is refused at Enable with the verdict REAL gives, and so is a set hold_enable."""

import math

import numpy as np
import pytest

from host.calrun import rezero
from host.rules.opening import Opening
from host.served import realcmd
from host.served.realsession import Session
from host.session import machsel
from tests.calfixtures import verify_zeros
from tests.livestub import real_live
from tests.emufix import SCALE

SEED_TRUTH_LEG3 = math.radians(1.4)


@pytest.fixture
def sim_hub(request, tmp_path, monkeypatch):
    monkeypatch.setenv("SP2_STATE_DIR", str(tmp_path / "state"))
    monkeypatch.setenv("SP2_CALIBRATION", str(tmp_path / "cal.json"))
    s = Session.opened(machsel.parse("emu"), Opening(scale=SCALE, powered=True))
    try:
        yield s
    finally:
        s.close()


def test_sim_hub_keeper_lives_in_its_own_state_dir(sim_hub, tmp_path):
    assert sim_hub.keeper is not None, "the SIM hub builds the whole-turn Keeper, as REAL does"
    assert sim_hub.keeper.path.startswith(str(tmp_path / "state")), sim_hub.keeper.path


def test_sim_enable_after_a_one_turn_relabel_enables_but_refuses_motion_as_real_does(sim_hub):
    """#1559: a turn doubt is a motion-only hold. Enable succeeds (the machine holds where its cranks read); a move is refused with the
    turn doubt and its remedy, and the platform does not move."""
    s = sim_hub
    s.clock.sleep(5.0)
    assert s.keeper.held is None  # the boot reads are the reference (boot_truth): nothing holds the SIM's first Enable
    before = s.machine.status().q.copy()
    truth = before.copy()
    truth[3] = SEED_TRUTH_LEG3
    rezero.rezero(s, truth, [3])  # leg 3 reads +1.4 deg: the reference
    verify_zeros(s)
    s.clock.sleep(0.3)
    assert s.keeper.held is None
    s.emulator.command("fault 3 turn -1")  # the whole-turn relabel (CONFIG window), as on the bench
    s.emulator.command("reboot 2")
    assert s.wait("off", 30.0)
    s.clock.sleep(0.3)
    s.drive_power(
        "enable"
    )  # #1559: Enable is not refused by a turn doubt (the keeper sets the hold in the Enable check)
    assert s.wait("on", 30.0)
    s.clock.sleep(0.3)
    assert s.keeper.held is not None and "continuity leg 3 k=-1" in s.keeper.held  # the motion-only hold stands
    on_q = s.machine.status().q.copy()
    target = s.ready()[0].home.copy()
    target[2] += 5.0  # a move off home: refused before any planning
    with pytest.raises(ValueError, match=r"move: turn_doubt: continuity leg 3 k=-1.*fix the whole turns first"):
        realcmd.move(real_live(s, emit=lambda msg: None), 1, {"type": "move", "target": target.tolist()})
    s.clock.sleep(0.3)
    assert np.allclose(s.machine.status().q, on_q, atol=1e-3), "the refused move drove the legs"


def test_sim_enable_refused_by_a_set_hold(sim_hub):
    s = sim_hub
    s.clock.sleep(5.0)
    rezero.rezero(s, s.machine.status().q.copy(), range(6))
    verify_zeros(s)
    s.clock.sleep(0.3)
    s.machine.hold_enable = "cal_pending: test hold"
    with pytest.raises(ValueError, match="enable: cal_pending: test hold"):
        s.drive_power("enable")


def test_enable_refuses_an_unreadable_leg(sim_hub):
    s = sim_hub
    s.clock.sleep(5.0)
    s.emulator.command("fault 3 mute")
    end = s.clock.now() + 5.0
    while s.machine.qok & (1 << 3) and s.clock.now() < end:
        s.clock.sleep(0.05)
    assert not s.machine.qok & (1 << 3)
    with pytest.raises(ValueError, match="no valid position"):
        s.machine.power("enable")
    assert s.machine.status().state != "on"
