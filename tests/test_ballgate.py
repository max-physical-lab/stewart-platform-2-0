"""control/ballgate.py: which sightings are the ball on the plate (size, reach, two that agree)."""

from control.ballgate import AIR_MM, GAP_S, SUNK_MM, V_MAX, BallGate

DT = 0.008


def tracked() -> BallGate:
    g = BallGate()
    assert g.judge(0.0, (10.0, 0.0), 0.0) == "unconfirmed"  # one sighting starts nothing
    assert g.judge(DT, (11.0, 0.0), 0.0) == "new"
    return g


def test_a_new_track_takes_two_sightings_that_agree():
    g = BallGate()
    assert g.judge(0.0, (10.0, 0.0), 0.0) == "unconfirmed"
    assert g.judge(DT, (-60.0, 90.0), 0.0) == "unconfirmed"  # elsewhere: not the same thing
    assert g.judge(2 * DT, (-59.0, 90.0), 0.0) == "new"


def test_a_stray_while_tracking_is_refused_and_the_ball_goes_on():
    g = tracked()
    assert g.judge(2 * DT, (80.0, -40.0), 0.0) == "far"
    assert g.judge(3 * DT, (13.0, 0.0), 0.0) == "track"
    assert g.judge(4 * DT, (80.0, -40.0), 0.0) == "far"  # (two strays with the ball seen in between confirm nothing)


def test_a_push_inside_the_balls_speed_is_taken_at_once():
    g = tracked()
    assert g.judge(2 * DT, (11.0 + V_MAX * DT, 0.0), 0.0) == "track"


def test_a_ball_lost_to_something_else_is_taken_back_on_its_second_frame():
    g = tracked()
    assert g.judge(2 * DT, (-110.0, 0.0), 0.0) == "far"
    assert g.judge(3 * DT, (-111.0, 0.0), 0.0) == "new"


def test_after_a_gap_the_ball_takes_two_frames_and_is_the_same_one_if_it_could_have_got_there():
    g = tracked()
    t = DT + 4 * GAP_S
    assert g.judge(t, (44.0, -124.0), 0.0) == "unconfirmed"
    assert g.judge(t + DT, (12.0, 0.0), 0.0) == "unconfirmed"
    assert g.judge(t + 2 * DT, (13.0, 0.0), 0.0) == "track"


def test_the_height_says_air_or_no_ball():
    g = tracked()
    assert g.judge(2 * DT, (12.0, 0.0), AIR_MM + 1) == "air"
    assert g.judge(3 * DT, (12.0, 0.0), -SUNK_MM - 1) == "sunk"
    assert g.judge(4 * DT, (12.0, 0.0), None) == "track"  # no diameter to tell: judged by its place
