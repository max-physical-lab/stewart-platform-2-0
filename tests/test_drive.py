"""The virtual SERVO42D (hwc/motor/emu/drive.py) against the bench
(docs/hardware/servo42d-model.md, the protection study), on a bare shaft and
on the machine (plant/plant.py)."""

import math

import numpy as np
import pytest

from hwc.motor.emu.drive import AT_TARGET, BRAKE, DEAF, PHASE_PAIRS, REENABLE, STALL_SENT, Drive
from plant.plant import Plant
from hwc.motor.emu.servo import RPM
from tests.built import servo

STALL = (math.radians(23), 0.202)  # the suggested 0x9D start values (servo42d-model §6)


class Shaft:
    """A drive on a motor shaft: α_cmd accelerates it, `load` (rad/s²) pulls
    on it; a jammed shaft cannot turn."""

    def __init__(self, td=2e-3, enabled=True, load=0.0):
        self.d = Drive(servo()[0], td, abs0=1.0)
        self.d.enabled = enabled
        self.t = self.th = self.om = 0.0
        self.load, self.jammed = load, False

    def run(self, seconds: float, each=None) -> None:
        DT = servo()[0]["dt"]
        for _ in range(round(seconds / DT)):
            a = self.d.step(self.t, self.th, self.om)
            self.om = 0.0 if self.jammed else self.om + (a + self.load) * DT
            self.th += self.om * DT
            self.t += DT
            if each:
                each(self)


def _tripped(s: Shaft, target=10.0) -> float:
    """Jam the shaft with a target far off until 0x9D trips: the trip time."""
    s.d.set_stall(s.t, *STALL)
    s.jammed = True
    s.d.f5(s.t, target, 1500, 0)
    seen = []
    s.run(0.5, lambda x: seen.append(x.t) if x.d.tripped and not seen else None)
    s.jammed = False
    return seen[0]


def test_an_f5_waits_out_the_drives_delay_and_others_act_when_served():
    s = Shaft(td=2.5e-3)
    s.d.f5(0.0, 1.0, 1000, 0)
    s.d.zero(0.0)  # served before the F5 starts
    s.run(2.4e-3)
    assert s.th == 0 and s.d.zero_at == 0.0
    s.run(0.05)
    assert s.th == pytest.approx(1.0, abs=0.02)  # the target counts from where 0x92 was taken (0 here)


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


@pytest.mark.parametrize("how", ["f7", "acc"])
def test_f3_0_is_taken_at_rest_after_f7_and_after_an_acc_move(how):
    s = Shaft()
    if how == "f7":
        s.d.f5(0.0, 1e3, 1000, 0)
        s.run(0.2)
        s.d.f7(s.t)
    else:
        s.d.f5(0.0, 20.0, 600, 50)  # 15 rad/s² ramps: ~3 s
    s.run(4.0)
    assert not s.d.braking  # F7: at rest, holding as after an F5
    s.d.f3(s.t, False)
    s.run(0.01)
    assert not s.d.enabled and s.d.refused == 0


def test_0x9d_trips_on_a_jam_frees_the_shaft_and_stays_tripped():
    s = Shaft()
    t = _tripped(s)
    assert t == pytest.approx(
        s.d.td + STALL[0] / (1500 * RPM) + STALL[1] + STALL_SENT - servo()[0]["td"], abs=1e-3
    )  # the reference runs at the F5's 1500 rpm: 23° off after 2.6 ms, then 202 ms in a row
    lag = s.d.read_err()
    assert lag == pytest.approx(-10.0, abs=1e-9)  # 0x39 = shaft − reference: negative, frozen
    s.run(3.0)
    assert s.d.tripped and not s.d.enabled and s.d.read_err() == lag  # latched, no self re-enable
    s.d.f3(s.t, True)  # void while tripped
    s.d.f5(s.t, 0.0, 1500, 0)  # dropped while tripped
    s.run(0.05)
    assert s.d.tripped and not s.d.enabled


def test_0x3d_reenables_in_place_after_1_32_s_and_shifts_the_coordinates():
    s = Shaft()
    _tripped(s)
    s.d.clear(s.t)
    t0 = s.t
    s.run(0.08)
    assert not s.d.tripped and not s.d.enabled  # the flag drops at once, the drive waits
    s.run(t0 + REENABLE - 0.01 - s.t)
    assert not s.d.enabled
    s.run(0.02)
    assert s.d.enabled
    s.run(0.3)
    assert abs(s.th) < 0.02  # in place: no catch-up to the 10 rad it was told
    assert s.d.delta == pytest.approx(-10.0, abs=1e-9)  # shifted by the frozen 0x39
    s.d.f5(s.t, 10.0, 1500, 0)  # the old number now means here (the firmware must resync)
    s.run(0.1)
    assert abs(s.th) < 0.02


def test_deaf_after_0x3d_holds_requests_back_and_keeps_their_order():
    s = Shaft()
    _tripped(s)
    s.d.clear(s.t)
    t0 = s.t
    s.run(DEAF[0] + 0.01)
    s.d.set_silence(s.t, 0.3)  # served inside the deaf window, then
    s.d.set_silence(s.t + 1e-3, 0.5)  # this one: the later must win
    s.run(0.05)
    assert s.d.silence == 0.0  # not yet
    s.run(DEAF[1] - (s.t - t0) + 1e-3)
    assert s.d.silence == 0.5  # both served when it hears again, in order


def test_f3_1_before_0x3ds_reenable_takes_its_place_and_shifts_once():
    s = Shaft()
    _tripped(s)
    s.d.zero(s.t)  # ignored while tripped
    s.d.clear(s.t + 0.01)
    s.run(0.4)
    assert s.d.zero_at == 0.0 and not s.d.enabled
    s.d.f3(s.t, True)
    s.run(0.01)
    assert s.d.enabled and s.d.delta == pytest.approx(-10.0, abs=1e-9)
    s.run(REENABLE)
    assert s.d.delta == pytest.approx(-10.0, abs=1e-9)  # not shifted again


def test_f3_off_on_at_rest_drops_the_lag_without_catching_up():
    s = Shaft(load=-50.0)  # a load it cannot fully hold back while disabled
    s.d.f5(0.0, 0.0, 1500, 0)
    s.run(0.1)
    s.d.f3(s.t, False)
    s.run(0.2)  # disabled: the load drags the shaft away
    away = s.th
    assert away < -0.5
    s.d.f3(s.t, True)
    s.run(0.3)
    assert s.th == pytest.approx(away, abs=0.05)  # holds where it was enabled
    assert s.d.delta == pytest.approx(away, abs=0.05)  # the target 0 now means `away`


def _ramp(s: Shaft, by: float, seconds: float) -> float:
    """The target led `by` rad farther in `seconds`, an F5 every 1/800 s, then a moment to settle: how far the shaft is from it."""
    start, n = s.d.read_pos(), round(seconds * 800)
    for k in range(1, n + 1):
        s.d.f5(s.t, start + by * k / n, 3000, 0)
        s.run(1 / 800)
    s.run(0.1)
    return abs(start + by - s.d.read_pos())


def test_a_drive_with_one_phase_follows_a_fast_move_sticks_in_a_slow_one_and_f3_off_on_cures_it():
    s = Shaft(enabled=False, load=-100.0)
    s.d.phase_next = math.pi / PHASE_PAIRS / 4  # no torque here, and every pi / PHASE_PAIRS from here
    s.d.f3(0.0, True)
    s.run(0.01)
    assert s.d.enabled and s.d.phase_off is not None and s.d.phase_next is None
    assert _ramp(s, 5.6, 0.3) < math.pi / PHASE_PAIRS  # (its inertia carries it over them)
    assert _ramp(s, 0.3, 1.0) > 0.2
    s.d.f5(s.t, s.d.read_pos(), 3000, 0)  # (held where it stands: an F3 0 is refused with a lag)
    s.run(0.05)
    s.d.f3(s.t, False)
    s.run(0.01)
    assert not s.d.enabled and s.d.phase_off is None
    s.d.f3(s.t, True)
    s.run(0.01)
    assert s.d.enabled and _ramp(s, 0.3, 1.0) < 0.02


def test_silence_stops_the_drive_in_place_still_enabled():
    s = Shaft()
    s.d.set_silence(0.0, 0.3)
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


def test_reads_keep_the_drive_alive():
    s = Shaft()
    s.d.set_silence(0.0, 0.3)
    s.d.f5(0.0, 1.0, 1500, 0)
    for _ in range(10):
        s.run(0.1)
        s.d.poll(s.t)
    assert not s.d.stopped


def test_f7_brakes_to_rest_in_about_a_tenth_of_a_second_and_holds_against_a_load():
    s = Shaft(load=-200.0)
    s.d.f5(0.0, 1e3, 1000, 0)
    s.run(0.3)
    assert abs(s.om) == pytest.approx(1000 * RPM, rel=0.05)
    s.d.f7(s.t)
    t0, rest = s.t, []
    s.run(0.3, lambda x: rest.append(x.t) if abs(x.om) < 2 * RPM and not rest else None)
    assert rest and rest[0] - t0 == pytest.approx(BRAKE, abs=0.02)
    held = s.th
    s.run(0.5)
    assert abs(s.th - held) < 0.02  # holds there, the load notwithstanding


def test_f7_in_a_slow_move_keeps_its_holding_torque_against_a_load():
    """#2033: the braking reference is bounded by its slew, but the velocity loop's correction is not clipped to the shaft's speed of that
    instant: at 20 RPM against a 200 rad/s² load the shaft stays within 0.003 rad of the braking reference while it brakes (clipped to
    |om| it was pushed 0.0071 rad off it, and snapped back when the hold engaged)."""
    s = Shaft(load=-200.0)
    s.d.f5(0.0, 1e3, 20, 0)
    s.run(0.5)
    assert s.om > 1.0  # a slow move, the load already eating part of it
    s.d.f7(s.t)
    lags = []
    s.run(0.5, lambda x: lags.append(abs(x.th - x.d.servo.r)) if x.d.braking else None)
    assert lags and max(lags) < 0.003
    assert abs(s.om) < 2 * RPM and not s.d.braking
    held = s.th
    s.run(0.5)
    assert abs(s.th - held) < 0.02  # holds there, the load notwithstanding


def test_an_f5_still_in_its_dead_time_does_not_undo_a_later_f7():
    s = Shaft(td=2.5e-3)
    s.d.f5(0.0, 1e3, 1000, 0)
    s.run(0.3)
    s.d.f5(s.t, 2e3, 1000, 0)  # in flight when the F7 lands
    s.d.f7(s.t + 0.5e-3)
    s.run(0.3)
    assert abs(s.om) < 2 * RPM and not s.d.braking  # braked to rest and holding, not off to 2e3


def test_reads_zero_and_the_absolute_angle():
    s = Shaft()
    s.d.f5(0.0, 1.0, 1000, 0)
    s.run(0.1)
    assert s.d.read_pos() == pytest.approx(s.th)
    a = s.d.read_abs()
    s.d.zero(s.t)
    s.run(0.01)
    assert s.d.read_pos() == pytest.approx(0, abs=1e-6) and abs(s.d.delta) < AT_TARGET
    assert s.d.read_abs() == pytest.approx(a)  # 0x35 does not move with 0x92
    s.d.f5(s.t, 0.5, 1000, 0)  # command coordinates follow the new zero
    s.run(0.1)
    assert s.d.read_pos() == pytest.approx(0.5, abs=AT_TARGET)


def test_on_the_machine_f7_holds_on_numpy_state():
    p = Plant(None)
    p.advance(0.2)
    for dv in p.drives:
        dv.f7(p.t)
    p.advance(p.t + 0.3)
    q0 = p.cranks()[0]
    p.advance(p.t + 0.3)
    assert np.abs(p.cranks()[0] - q0).max() < 1e-4  # holding the platform after F7


def test_released_drives_give_no_torque_the_platform_falls_where_nothing_holds_it():
    p = Plant(None, hold=0.0)  # (the gearbox's hold off: tests/test_release_hold.py has it on)
    p.advance(0.2)
    z0 = p.pose()[2]
    for dv in p.drives:
        dv.f3(p.t, False)
    t0, peak = p.t, 0.0
    for k in range(1, 16):  # the peak, not the rate at 0.15 s: it lands on the stops at ~0.13 s and rebounds
        p.advance(t0 + 0.01 * k)
        peak = max(peak, float(np.abs(p.cranks()[1]).max()))
    assert all(not dv.enabled for dv in p.drives)
    assert p.pose()[2] < z0 - 5  # falls under its own weight (no hold, the detent a placeholder 0)
    assert peak > 2.0  # the cranks are back-driven (3.56 rad/s at 0.10 s)


def test_an_unpowered_plant_starts_with_the_drives_disabled():
    p = Plant(None, powered=False)
    assert not any(dv.enabled for dv in p.drives)
    p.f5(np.full(6, 1.0), 1000, 0)
    p.advance(0.01)
    assert not p.alpha.any()
