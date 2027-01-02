"""host/base/tracking.py: the one score of a motion (what it was told against what it did), by hand-made series."""

import numpy as np

from host.base import tracking

HOME = [0.0] * 6


def _z(*z):
    return [[0, 0, v, 0, 0, 0] for v in z]


def test_a_plate_that_arrives_and_stays_has_reach_settle_and_lateness():
    t = [i / 10 for i in range(11)]  # 0 .. 1 s, a sample every 0.1 s
    pose = _z(*[min(10.0, 20 * x) for x in t])  # 20 mm/s up to the target, there from 0.5 s
    s = tracking.score(t, pose, pose, target=[0, 0, 10, 0, 0, 0], t_cmd=0.0, planned_s=0.4)
    assert s["reach_s"] == 0.5 and s["settle_s"] == 0.5  # (0.4 s is 8 mm: 2 mm off; 0.5 s is on it)
    assert (
        s["late_s"] == 0.1
        and s["planned_s"] == 0.4
        and s["final_mm"] == 0.0
        and s["secs"] == 1.0
        and s["samples"] == 11
    )
    assert s["tol"] == {"mm": tracking.MOVE_TOL_MM, "deg": tracking.MOVE_TOL_DEG}


def test_an_overshoot_reaches_early_and_settles_late():
    t = [i / 10 for i in range(11)]
    pose = _z(
        0, 2, 4, 6, 8, 10, 12, 11.5, 10.5, 10, 10
    )  # on the target at 0.5 s, out again at 0.6 s, back inside at 0.8 s
    s = tracking.score(t, pose, pose, target=[0, 0, 10, 0, 0, 0], t_cmd=0.0)
    assert s["reach_s"] == 0.5 and s["settle_s"] == 0.8  # (8 mm is 2 mm off; the 1 mm band is first entered at 0.5 s)
    assert s["late_s"] is None  # (no plan to be late against)


def test_a_plate_that_never_settles_says_none_not_a_guess():
    t = [0.0, 0.1, 0.2, 0.3]
    s = tracking.score(t, _z(0, 3, 6, 7), _z(0, 3, 6, 7), target=[0, 0, 10, 0, 0, 0], t_cmd=0.0, planned_s=0.3)
    assert s["final_mm"] == 3.0 and s["reach_s"] is None and s["settle_s"] is None and s["late_s"] is None


def test_the_tracking_error_is_to_the_setpoint_and_a_script_has_no_target():
    t = [1.0, 1.5, 2.0]
    pose = [[0] * 6, [3, 4, 0, 0, 0, 0.2], [0] * 6]
    s = tracking.score(t, pose, [[0] * 6] * 3)
    assert s["secs"] == 1.0 and s["samples"] == 3 and "final_mm" not in s
    assert s["track_mm"]["max"] == 5.0 and s["track_deg"]["max"] == 0.2
    assert s["track_mm"]["rms"] == round((25 / 3) ** 0.5, 3)
    inside = tracking.score(t, pose, [[0] * 6] * 3, start=1.5, end=2.0)  # (a script's own stretch of its recording)
    assert inside["samples"] == 2 and inside["secs"] == 0.5


def test_samples_before_the_command_are_not_the_motion_and_no_samples_is_said_so():
    t = [0.0, 1.0, 2.0, 3.0]
    pose = _z(50, 50, 10, 10)
    s = tracking.score(t, pose, pose, target=[0, 0, 10, 0, 0, 0], t_cmd=2.0)
    assert s["samples"] == 2 and s["reach_s"] == 0.0 and s["settle_s"] == 0.0  # (it stood there when told)
    none = tracking.score([5.0], _z(1), _z(1))
    assert none["measured"] is False and "fewer than two" in none["why"]


def test_a_rotation_outside_the_band_is_not_arrived_and_final_deg_is_the_rotation():
    """z is on the target from the start; roll stays 0.6 deg off (the band is 0.5): never reached, final_deg says so, final_mm does not."""
    t = [i / 10 for i in range(6)]
    pose = [[0, 0, 10.0, 0.6, 0, 0]] * 6
    s = tracking.score(t, pose, pose, target=[0, 0, 10, 0, 0, 0], t_cmd=0.0)
    assert s["reach_s"] is None and s["settle_s"] is None
    assert s["final_mm"] == 0.0 and s["final_deg"] == 0.6


def test_lateness_is_measured_from_the_settle_not_from_the_first_reach():
    t = [i / 10 for i in range(11)]
    pose = _z(0, 2, 4, 6, 8, 10, 12, 11.5, 10.5, 10, 10)  # reaches at 0.5 s, settles at 0.8 s
    s = tracking.score(t, pose, pose, target=[0, 0, 10, 0, 0, 0], t_cmd=0.0, planned_s=0.5)
    assert s["reach_s"] == 0.5 and s["settle_s"] == 0.8 and s["late_s"] == 0.3


def test_the_one_arrival_rule_is_inclusive_in_both_axes_and_takes_arrays():
    assert tracking.arrived(tracking.MOVE_TOL_MM, tracking.MOVE_TOL_DEG)
    assert not tracking.arrived(tracking.MOVE_TOL_MM + 0.01, 0.0) and not tracking.arrived(
        0.0, tracking.MOVE_TOL_DEG + 0.01
    )
    assert tracking.arrived(np.array([0.0, 2.0]), np.array([0.0, 0.0])).tolist() == [True, False]
    assert tracking.residual([0, 0, 3, 0, 4, 0], [0, 0, 0, 0, 0, 0]) == (3.0, 4.0)


def test_a_plate_exactly_at_the_tolerance_has_arrived():
    """The edge of `arrived` (<=) as the score's reach and settle read it: 1 mm off is on the target, 1.001 mm is not."""
    t = [0.0, 0.5, 1.0]
    on = tracking.score(t, _z(9.0, 9.0, 9.0), _z(9.0, 9.0, 9.0), target=[0, 0, 10, 0, 0, 0], t_cmd=0.0)
    assert on["reach_s"] == 0.0 and on["settle_s"] == 0.0 and on["final_mm"] == 1.0
    off = tracking.score(t, _z(8.999, 8.999, 8.999), _z(8.999, 8.999, 8.999), target=[0, 0, 10, 0, 0, 0], t_cmd=0.0)
    assert off["reach_s"] is None and off["settle_s"] is None


def test_the_worst_tracking_error_says_when_it_was_from_the_window_start():
    t = [1.0, 1.5, 2.0]
    pose = [[0] * 6, [3, 4, 0, 0, 0, 0], [0] * 6]
    assert tracking.score(t, pose, [[0] * 6] * 3)["track_mm"]["at_s"] == 0.5
    assert (
        tracking.score(t, pose, [[0] * 6] * 3, start=1.5, end=2.0)["track_mm"]["at_s"] == 0.0
    )  # (from the stretch's own start)
    assert tracking.score(t, pose, [[0] * 6] * 3, t_cmd=1.25)["track_mm"]["at_s"] == 0.25


def test_each_legs_own_read_age_is_in_the_read_block_and_a_never_read_leg_is_null():
    t = [0.0, 0.1, 0.2]
    pose = [[0] * 6] * 3
    legs = np.array([[0.01, 0.2, np.nan], [0.02, 0.1, np.nan], [0.03, 0.05, np.nan]])  # (s; legs 2..5 never read: NaN)
    legs = np.hstack([legs, np.full((3, 3), np.nan)])
    s = tracking.score(t, pose, pose, age=np.nanmax(legs, axis=1), fresh_s=0.1, age_legs=legs)
    assert s["read"]["legs_ms"][0] == {"max": 30.0, "p95": 29.0} and s["read"]["legs_ms"][1]["max"] == 200.0
    assert s["read"]["legs_ms"][2] is None and len(s["read"]["legs_ms"]) == 6
    assert s["read"]["oldest_legs"] == [1]  # (legs are numbered 0-5 everywhere an agent reads them)
    tie = np.array([[0.01, 0.01, 0.0, 0.0, 0.0, 0.0]] * 3)
    assert tracking.score(t, pose, pose, age=tie.max(axis=1), fresh_s=0.1, age_legs=tie)["read"]["oldest_legs"] == [
        0,
        1,
    ]


def test_the_oldest_read_says_when_it_was():
    t = [0.0, 0.1, 0.2, 0.3]
    pose = [[0] * 6] * 4
    s = tracking.score(t, pose, pose, age=[0.01, 0.2, np.nan, 0.05], fresh_s=0.1)
    assert (
        s["read"]["age_ms"]["max"] == 200.0 and s["read"]["age_ms"]["at_s"] == 0.1
    )  # (a NaN sample, a leg not read yet, is not the oldest)


def test_the_oldest_reads_time_is_from_the_windows_start_and_skips_reads_not_there_yet():
    """f77c13814: `at_s` is s from the window's start (not the host clock), and a NaN age before the oldest does not shift which sample is named."""
    t = [50.0, 50.1, 50.2, 50.3]
    pose = [[0] * 6] * 4
    s = tracking.score(t, pose, pose, age=[np.nan, 0.01, 0.2, 0.05], fresh_s=0.1)
    assert s["read"]["age_ms"]["max"] == 200.0 and s["read"]["age_ms"]["at_s"] == 0.2


def test_a_held_old_read_is_not_counted_as_plate_error():
    """#635: a pose made of a read past its age limit (a leg not read yet: NaN) is not where the plate was; `read` still says how much."""
    t, still = [i / 10 for i in range(5)], _z(0, 0, 0, 0, 0)
    pose = _z(0, 24, 0, 24, 0)  # the two samples with an old read show a plate 24 mm off
    age = [0.01, 0.4, 0.01, float("nan"), 0.01]
    s = tracking.score(t, pose, still, target=[0] * 6, t_cmd=0.0, age=age, fresh_s=0.1)
    assert s["track_mm"]["max"] == 0.0 and s["samples"] == 3 and s["secs"] == 0.4 and s["read"]["stale_share"] == 0.4
    assert s["settle_s"] == 0.0 and s["final_mm"] == 0.0
    fresh = tracking.score(t, pose, still, age=[0.01] * 5, fresh_s=0.1)
    assert fresh["track_mm"]["max"] == 24.0 and fresh["samples"] == 5  # (the same poses read in time are the plate's)


def test_a_motion_with_no_fresh_reads_is_not_scored():
    s = tracking.score([0.0, 0.1, 0.2], _z(0, 9, 9), _z(0, 0, 0), age=[0.01, 0.4, 0.4], fresh_s=0.1)
    assert s["measured"] is False and "track_mm" not in s and "only 1 of 3" in s["why"]
    assert s["read"]["stale_share"] == 0.6667 and s["secs"] == 0.2


def test_a_window_that_ends_on_stale_reads_says_how_much_it_left_out():
    """The numbers rest on the last fresh sample; `secs` runs to the window's last one: `left_out` and `tail_s` are the difference."""
    t = [i / 10 for i in range(11)]
    pose = _z(*[min(10.0, 20 * x) for x in t])
    age = np.array([0.01] * 7 + [0.3] * 4)  # (the last four reads are past the 0.1 s limit)
    s = tracking.score(t, pose, pose, target=[0, 0, 10, 0, 0, 0], t_cmd=0.0, age=age, fresh_s=0.1)
    assert s["secs"] == 1.0 and s["samples"] == 7 and s["left_out"] == 4 and s["tail_s"] == 0.4
    whole = tracking.score(t, pose, pose, target=[0, 0, 10, 0, 0, 0], t_cmd=0.0, age=np.full(11, 0.01), fresh_s=0.1)
    assert whole["left_out"] == 0 and whole["tail_s"] == 0.0
    assert "left_out" not in tracking.score(
        t, pose, pose, t_cmd=0.0
    )  # (no ages given: nothing was judged, nothing left out)


def test_a_read_exactly_at_the_limit_is_still_fresh():
    t = [i / 10 for i in range(5)]
    s = tracking.score(t, _z(*[0.0] * 5), _z(*[0.0] * 5), t_cmd=0.0, age=np.full(5, 0.1), fresh_s=0.1)
    assert s["samples"] == 5 and s["left_out"] == 0
