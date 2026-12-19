"""#346: the SIM hub's Enable goes through the same whole-turn gate as the REAL hub's (host/safety/lastpose.py Keeper, built by
Session.opened for every hub). Opened the way the hub opens its machine (host/served/realbuild.py -> Session.opened), a one-turn relabel
of a leg is refused at Enable with the verdict REAL gives, and so is a set hold_enable."""

import math

import pytest

from host.calrun import rezero
from host.rules.opening import Opening
from host.served.realsession import Session
from host.session import machsel
from tests.calfixtures import verify_zeros

SEED_TRUTH_LEG3 = math.radians(1.4)


@pytest.fixture(
    params=["0", "1"], ids=["python", "daemon"]
)  # both runners: an emu session runs Python unless SP2_RTCORE says so (#1507)
def sim_hub(request, tmp_path, monkeypatch):
    monkeypatch.setenv("SP2_RTCORE", request.param)
    monkeypatch.setenv("SP2_STATE_DIR", str(tmp_path / "state"))
    monkeypatch.setenv("SP2_CALIBRATION", str(tmp_path / "cal.json"))
    s = Session.opened(machsel.parse("emu"), Opening(scale=0.25, powered=True))
    try:
        yield s
    finally:
        s.close()


def test_sim_hub_keeper_lives_in_its_own_state_dir(sim_hub, tmp_path):
    assert sim_hub.keeper is not None, "the SIM hub builds the whole-turn Keeper, as REAL does"
    assert sim_hub.keeper.path.startswith(str(tmp_path / "state")), sim_hub.keeper.path


def test_sim_enable_after_a_one_turn_relabel_is_refused_as_real_refuses(sim_hub):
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
    with pytest.raises(ValueError, match="continuity leg 3 k=-1"):
        s.drive_power("enable")
    assert s.machine.status().state != "on"


def test_sim_enable_refused_by_a_set_hold(sim_hub):
    s = sim_hub
    s.clock.sleep(5.0)
    rezero.rezero(s, s.machine.status().q.copy(), range(6))
    verify_zeros(s)
    s.clock.sleep(0.3)
    s.machine.hold_enable = "cal_pending: test hold"
    with pytest.raises(ValueError, match="enable: cal_pending: test hold"):
        s.drive_power("enable")
