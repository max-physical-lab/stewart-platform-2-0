"""The virtual SERVO42D (balance/drive.py) on an unloaded shaft, and released
drives on the machine (balance/plant.py)."""

import math

import numpy as np
import pytest

from balance.drive import AT_TARGET, BRAKE, REENABLE, Drive
from balance.plant import Plant
from balance.servo import RPM, load

P, _ = load()
DT = P["dt"]


class Shaft:
    """A drive on a free motor shaft: α_cmd is the acceleration (no load)."""

    def __init__(self, td=2e-3, enabled=True):
        self.d = Drive(P, td, abs0=1.0)
        self.d.enabled = enabled
        self.t = self.th = self.om = 0.0
        self.jammed = False  # held fast: it cannot turn

    def run(self, seconds: float, each=None) -> None:
        for _ in range(round(seconds / DT)):
            a = self.d.step(self.t, self.th, self.om)
            self.om = 0.0 if self.jammed else self.om + a * DT
            self.th += self.om * DT
            self.t += DT
            if each:
                each(self)


def test_a_command_waits_out_the_drives_delay():
    s = Shaft(td=2.5e-3)
    s.d.f5(0.0, 1.0, 1000, 0)
    s.run(2.4e-3)
    assert s.th == 0
    s.run(0.05)
    assert s.th == pytest.approx(1.0, abs=0.02)


def test_a_disabled_drive_ignores_f5_and_gives_no_torque():
    s = Shaft(enabled=False)
    s.d.f5(0.0, 1.0, 1000, 0)
    s.om = 2.0
    s.run(0.05)
    assert s.d.step(s.t, s.th, s.om) == 0 and s.om == 2.0  # coasting: nothing acts on it


def test_f3_0_is_refused_while_running_and_taken_at_rest():
    s = Shaft()
    s.d.f5(0.0, 20.0, 1500, 0)
    s.d.f3(0.005, False)
    s.run(0.02)
    assert s.d.enabled and s.d.refused == 1
    s.run(0.5)
    s.d.f3(s.t, False)
    s.run(0.01)
    assert not s.d.enabled


def test_a_jammed_shaft_trips_0x9d_and_reenables_where_it_is_without_catching_up():
    s = Shaft()
    s.d.configure(0.0, math.radians(23), 0.202, 0.0)  # the suggested start values (servo42d-model §6)
    s.jammed = True
    s.d.f5(0.0, 10.0, 1500, 0)  # 1.6 turns away, the shaft held: the lag stays over 23°
    tripped = []
    s.run(0.5, lambda x: tripped.append(x.t) if x.d.tripped and not tripped else None)
    assert tripped and tripped[0] == pytest.approx(0.202 + 2e-3, abs=1e-3)  # 23° for 202 ms in a row
    assert not s.d.enabled and s.d.step(s.t, s.th, s.om) == 0  # free: no torque
    s.jammed = False  # cleared by hand
    s.run(tripped[0] + REENABLE - s.t + 1e-3)
    assert s.d.enabled and not s.d.tripped
    s.run(0.3)
    assert abs(s.th) < 0.02  # re-enabled in place: no catch-up to the 10 rad it was told
    # the dropped lag moved the command coordinates: the old target now means "here"
    assert s.d.delta == pytest.approx(-10.0, abs=1e-6)
    s.d.f5(s.t, 10.0, 1500, 0)  # the same number again: stays (the firmware must resync, §5)
    s.run(0.1)
    assert abs(s.th) < 0.02


def test_silence_stops_the_drive_in_place_still_enabled():
    s = Shaft()
    s.d.configure(0.0, 0.0, 0.0, 0.3)
    s.d.f5(0.0, 2.0, 1500, 0)
    s.run(0.25)
    assert s.th == pytest.approx(2.0, abs=0.02) and not s.d.stopped
    s.d.f5(s.t, 50.0, 300, 0)  # a slow move, then nothing more for this drive
    s.run(0.35)
    assert s.d.stopped and s.d.enabled
    stop = s.th
    s.run(0.3)
    assert abs(s.th - stop) < 0.1 < abs(50 - stop)  # held where the silence caught it
    s.d.f5(s.t, stop + 1.0, 1500, 0)  # a frame again: moves on
    s.run(0.1)
    assert s.th == pytest.approx(stop + 1.0, abs=0.02) and not s.d.stopped


def test_f7_brakes_to_rest_in_about_a_tenth_of_a_second():
    s = Shaft()
    s.d.f5(0.0, 1e3, 1000, 0)
    s.run(0.3)
    assert abs(s.om) == pytest.approx(1000 * RPM, rel=0.05)
    s.d.f7(s.t)
    s.run(BRAKE + 2e-3 + 0.03)
    assert abs(s.om) < 2 * RPM


def test_reads_zero_and_the_absolute_angle():
    s = Shaft()
    s.d.f5(0.0, 1.0, 1000, 0)
    s.run(0.1)
    assert s.d.read_pos() == pytest.approx(s.th)
    s.d.zero(s.t)
    s.run(0.01)
    assert s.d.read_pos() == pytest.approx(0, abs=1e-6) and s.d.delta == 0
    assert s.d.read_abs() == pytest.approx((s.th + 1.0) % (2 * math.pi))
    s.d.f5(s.t, 0.5, 1000, 0)  # command coordinates follow the new zero
    s.run(0.1)
    assert s.d.read_pos() == pytest.approx(0.5, abs=AT_TARGET)


def test_released_drives_let_the_platform_fall():
    p = Plant(None)
    p.advance(0.2)
    z0 = p.pose()[2]
    for dv in p.drives:
        dv.f3(p.t, False)
    p.advance(p.t + 0.15)
    assert all(not dv.enabled for dv in p.drives)
    assert p.pose()[2] < z0 - 5  # falls under its own weight (no detent or friction: placeholders 0)
    q, qd = p.cranks()
    assert np.abs(qd).max() > 0.5  # the cranks are back-driven


def test_an_unpowered_plant_starts_with_the_drives_disabled():
    p = Plant(None, powered=False)
    assert not any(dv.enabled for dv in p.drives)
    p.f5(np.full(6, 1.0), 1000, 0)
    p.advance(0.01)
    assert not p.alpha.any()
