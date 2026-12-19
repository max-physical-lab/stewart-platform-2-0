"""#1513: after a G474 reboot the CONFIG names the keeper's reference (host/safety/lastpose.py `boot_ref`), on both runners. The firmware
picks each leg's whole turn nearest that reference (firmware/g474/core/fw_turn.c), so a reference that did not follow a rezero brings a
leg back a whole turn off. The Python link asks `boot_ref` at each CONFIG (host/link/linkcore.py); sp2-daemon holds the reference the host
last sent it (host/rtclient/machine.py `refresh_ref`, rtcore/crates/sp2-daemon/src/serial_io.rs `set_q_ref`)."""

import math

import pytest

from host.calrun import rezero
from host.rules.opening import Opening
from host.served.realsession import Session
from host.session import machsel
from tests.calfixtures import verify_zeros

SEED_TRUTH_LEG3 = math.radians(1.4)
TURN = 2 * math.pi / 16  # one whole turn of a drive's count, in crank rad (gear 16)


@pytest.fixture(params=["0", "1"], ids=["python", "daemon"])
def sim_hub(request, tmp_path, monkeypatch):
    monkeypatch.setenv("SP2_RTCORE", request.param)
    monkeypatch.setenv("SP2_STATE_DIR", str(tmp_path / "state"))
    monkeypatch.setenv("SP2_CALIBRATION", str(tmp_path / "cal.json"))
    s = Session.opened(machsel.parse("emu"), Opening(scale=0.25, powered=True))
    try:
        yield s
    finally:
        s.close()


def test_after_a_rezero_a_clean_g474_reboot_brings_every_leg_back_to_its_angle(sim_hub):
    s = sim_hub
    s.clock.sleep(5.0)
    truth = s.machine.status().q.copy()
    truth[3] = SEED_TRUTH_LEG3
    rezero.rezero(
        s, truth, [3]
    )  # leg 3 is relabelled by a whole turn: the reference the open started from is a turn off now
    verify_zeros(s)
    s.clock.sleep(0.3)
    before = s.machine.status().q.copy()
    s.emulator.command("reboot 2")  # no fault: the drives' counts are as they were
    assert s.wait("off", 30.0)
    s.clock.sleep(0.3)
    after = s.machine.status().q.copy()
    off = [round((a - b) / TURN, 2) for a, b in zip(after, before, strict=True)]
    assert all(abs(k) < 0.25 for k in off), f"a leg came back off by {off} turns (before {before}, after {after})"
    assert s.keeper.held is None, s.keeper.held
