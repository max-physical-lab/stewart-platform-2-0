"""#1869 on the G474's own firmware (host/emu/cmachine.py): a drive that answers the ping and refuses a setting at every boot. The look is the real
one (host/served/realreprobe.py power_step), the session a stand-in around it (tests/realturn_box.py). Needs the built assets."""

from __future__ import annotations

import numpy as np

from host.base.machines import const
from host.served.realturn import waiting_view
from tests.realturn_box import (
    GAP,
    LEG,
    SEED,
    PlantCamera,
    Rig,
    boot_machine,
    look_once,
    mute_drives,
    power_back,
    power_gap,
)
from hwc.motor.linkvocab import MPWR_OFF, MPWR_ON

AUTO_REPORT = 0x01  # the setting every boot writes, whatever the drive holds (firmware/g474/core/fw_boot.c)
OTHER = 4


def _looks(rig: Rig, seconds: float) -> bool:
    """The wait's looks for `seconds` of plant time; True: the session is drivable."""
    end = rig.m.plant.t + seconds
    while rig.m.plant.t < end:
        if look_once(rig):
            return True
    return False


def _waiting_on_a_drive_that_refuses_its_boot(tmp_path):
    m = boot_machine(tmp_path)
    rig = Rig(m, str(tmp_path / "last_pose.json"), PlantCamera(m, SEED))
    power_gap(m, {})
    m.world.refuse.add((LEG, AUTO_REPORT))
    power_back(rig)
    return m, rig


def test_a_drive_whose_trouble_ends_is_booted_with_nobody(tmp_path):
    m, rig = _waiting_on_a_drive_that_refuses_its_boot(tmp_path)
    assert not _looks(rig, 6.0)
    m.world.refuse.clear()
    assert _looks(rig, 15.0) and np.all(np.isfinite(m.status().q))


def test_a_drive_that_refuses_its_boot_is_rebooted_now_and_then_and_handed_over_and_the_next_commands_lead_out(
    tmp_path,
):
    m, rig = _waiting_on_a_drive_that_refuses_its_boot(tmp_path)
    assert not _looks(rig, 10.0)
    assert 2 <= rig.reboots.count(LEG) <= 4 and all(rig.reboots.count(leg) == 1 for leg in range(6) if leg != LEG)
    view = waiting_view(rig.s)
    assert view is not None and view["turns"][str(LEG)].startswith("boot failed") and f"leg {LEG}: " in view["why"]
    assert view["next"] == ["power motor off"]
    m.world.refuse.clear()  # (its cable is mended)
    m.motor_power(MPWR_OFF)
    rig.s.clock.sleep(const("MPWR_DWELL_S") + 0.1)
    m.motor_power(MPWR_ON)
    assert _looks(rig, 10.0) and np.all(np.isfinite(m.status().q))


def test_a_handed_over_drive_that_restarts_is_booted_with_nobody(tmp_path):
    m, rig = _waiting_on_a_drive_that_refuses_its_boot(tmp_path)
    assert not _looks(rig, 25.0)  # (its next try is still far off)
    m.world.fault(LEG, "mute")
    assert not _looks(rig, 2.0)
    tries = rig.reboots.count(LEG)
    m.world.refuse.clear()
    m.world.fault(LEG, "mute", on=False)
    assert _looks(rig, 8.0) and rig.reboots.count(LEG) == tries + 1


def test_a_drive_that_came_up_enabled_beside_it_does_not_hide_the_hand_over(tmp_path):
    """The G474 holds that drive and refuses its Release while the other leg's boot failed: only the other's boot can end it."""
    m = boot_machine(tmp_path)
    rig = Rig(m, str(tmp_path / "last_pose.json"), PlantCamera(m, SEED))
    power_gap(m, {}, gap=GAP)
    m.world.refuse.add((LEG, AUTO_REPORT))
    power_back(rig)
    mute_drives(m)
    m.world.fault(LEG, "mute", on=False)
    assert not _looks(rig, 1.0) and rig.reboots.count(LEG) == 1
    drive = m.world.p.drives[OTHER]
    drive.found_enabled(drive.theta)
    mute_drives(m, on=False)
    assert not _looks(rig, 12.0)
    st = m.status()
    assert st.drives[OTHER] == "on" and not np.isfinite(st.q[[LEG, OTHER]]).any()
    view = waiting_view(rig.s)
    assert view is not None and view["next"] == ["power motor off"]
    assert {leg: word.split(":")[0] for leg, word in view["turns"].items()} == {
        str(LEG): "boot failed",
        str(OTHER): "boot failed",
    }
    assert "no origins" in view["why"] and rig.reboots.count(OTHER) == 0
    m.world.refuse.clear()  # (the other's release is taken once this one has booted, with nobody)
    assert _looks(rig, 25.0) and np.all(np.isfinite(m.status().q)) and rig.reboots.count(OTHER) >= 1
