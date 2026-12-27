"""control/balancer.py Balancer: whatever the estimate does, the tilt it streams stays within the cap, the rate and the
acceleration bounds (by construction, not by a clamp at the end); and the loop it closes on a noisy camera is quiet, settles
and holds (an ideal ball and plate, the real filter)."""

import math
from typing import Any

import numpy as np
import pytest
from numpy.typing import ArrayLike, NDArray

from control.balancer import (
    BEHIND_MM,
    KF_TUNABLE,
    PAST_MM,
    PUSH,
    TUNABLE,
    Balancer,
    ControlSpec,
    gains,
    trial_overrides,
)
from control.kfkernel import OFF_MM
from control.reference import path
from core.angle import DEG
from core.units import G_MM
from tests.estimates import ball_at, no_ball

K_BALL, PIVOT = 0.4, (0.0, 0.0, 60.0)
DT = 0.0025  # s, a regular tick of the tests that write their own
RATE = (
    G_MM / (1 + K_BALL) * 66.0 * DEG
)  # mm/s³: a rate bound to shape the law with (a bound law takes its own from the crank)
# ticks: regular, skipped, catch-up, and stalls longer than the shaper's 1/ω
TICKS, SHARE = [0.0012, 0.0013, 0.0025, 0.00025, 0.03, 0.12], [0.44, 0.44, 0.05, 0.05, 0.015, 0.005]


@pytest.mark.parametrize("w", [3.0, 15.0, 60.0])
def test_the_lqr_closes_a_stable_loop(w: float) -> None:
    spec = ControlSpec()
    c = spec.calm
    A = np.array([[0, 1, 0, 0, 0], [0, 0, 0, 0, 1], [0, 0, -c, 0, 0], [0, 0, w, -w, 0], [0, 0, 0, w, -w]], float)
    B = np.array([0, 0, c, 0, 0.0])
    assert np.real(np.linalg.eigvals(A - np.outer(B, gains(spec, w)))).max() < 0


def test_a_law_neither_bound_nor_shaped_does_not_run() -> None:
    with pytest.raises(RuntimeError, match="not bound"):
        Balancer(K_BALL, PIVOT, 12.0)(0.0, no_ball())
    for bad in (0.0, 90.0, float("nan")):
        with pytest.raises(ValueError, match="cone"):
            Balancer(K_BALL, PIVOT, bad)


def adversarial(cone: float, seed: int) -> tuple[Balancer, NDArray[np.float64], NDArray[np.float64]]:
    """The law under estimates that jump every camera frame (±100 mm, ±800 mm/s, ±600 mm/s²), lies and rolls, losses, and target changes."""
    rng = np.random.default_rng(seed)
    law = Balancer(K_BALL, PIVOT, cone)
    law.shape(15.0, RATE)
    t, frame = 0.0, 0.0
    est = no_ball()
    ts: list[float] = []
    aa: list[NDArray[np.float64]] = []
    for _ in range(6000):
        t += float(rng.choice(TICKS, p=SHARE))
        if t >= frame:
            frame = t + 1 / 120
            pos, vel, pull = rng.uniform(-100, 100, 2), rng.uniform(-800, 800, 2), rng.uniform(-600, 600, 2)
            est = ball_at(pos, vel, pull, rng.uniform(0, 600), lies=rng.random() < 0.2, level=rng.uniform(-300, 300, 2))
            est["ok"] = rng.random() > 0.03
            if rng.random() < 0.02:
                law.set_target(rng.uniform(-70, 70, 2))
        law(t, est)
        ts.append(t)
        aa.append(law.a.copy())
    return law, np.array(ts), np.array(aa)


@pytest.mark.parametrize("cone", [3.0, 12.0, 23.2])
def test_whatever_the_estimate_does_the_command_stays_within_its_bounds(cone: float) -> None:
    for seed in range(3):
        law, ts, a = adversarial(cone, seed)
        dt = np.diff(ts)
        v = np.diff(a, axis=0) / dt[:, None]
        acc = np.linalg.norm(np.diff(v, axis=0), axis=1) / (
            (dt[1:] + dt[:-1]) / 2
        )  # as host/safety/accel.py guard_reading
        regular = (dt[1:] <= 1 / law.omega) & (dt[:-1] <= 1 / law.omega)
        assert np.linalg.norm(a, axis=1).max() <= law.a_cap * (1 + 1e-12)
        assert np.linalg.norm(v, axis=1).max() <= law.w_cap * (1 + 1e-9)
        assert acc[regular].max() <= 2 * law.omega * law.w_cap * (1 + 1e-9)
        assert acc.max() <= 4 * law.omega * law.w_cap * (1 + 1e-9)
        assert acc.max() > law.omega * law.w_cap  # the walk gets near the bound: a test that can fail


def test_a_long_tick_steps_the_shaper_by_the_exact_held_input_step() -> None:
    """From rest on a held estimate, one long tick moves the plate by the exact steps of the stages (x0, then the shaper's two), not by the explicit
    factors: at 40 ms the explicit step reaches about 0.39 of the wanted tilt, the exact one about 0.18 (#2020)."""
    law = law_at()
    law.shape(18.5, 1e9)  # (no rate clip: the step factors alone are read)
    est = ball_at((-60.0, 0.0))  # at rest, pulled by nothing: the wanted tilt is -K0*e along x, the stages at rest
    assert law.K is not None
    want = -float(law.K[0]) * -60.0
    assert want > 0
    for t in (0.0, 0.04, 0.08):
        law(t, est)
    assert 0 < law.a[0] < 0.25 * want, (law.a, want)


def law_at(target: ArrayLike = (0.0, 0.0), tilt: ArrayLike = (0.0, 0.0)) -> Balancer:
    """The bench's law, its plate at rest under the `tilt` (mm/s²), told `target`; no way is planned to it."""
    law = Balancer(0.55, PIVOT, 19.5, ControlSpec(plan=0.0))
    law.shape(18.5, 4700.0)
    law.set_target(target)
    law.a = law.x1 = law.x0 = np.array(tilt, float)
    return law


def streamed(law: Balancer, est: dict[str, Any], secs: float, dt: float = 1 / 800) -> NDArray[np.float64]:
    """The tilt (n, 2) of each tick for `secs` under one estimate."""
    return np.array([(law(i * dt, est), law.a.copy())[1] for i in range(round(secs / dt))])


@pytest.mark.parametrize("off", [(0.0, 0.0), (6.0, -7.0)])
def test_a_ball_that_lies_where_it_may_stay_leaves_the_plate_still(off: tuple[float, float]) -> None:
    """The plate goes to the tilt under which nothing pulls the ball, whatever the place says, and stands there."""
    pull = np.array([90.0, -40.0])
    a = streamed(law_at(), ball_at(off, pull=pull, drag=113.0, lies=True), 3.0)
    assert np.allclose(a[-800:], -pull, atol=0.5)


def test_a_bump_that_the_ball_has_left_before_the_plate_gets_to_answer_is_not_answered() -> None:
    slow, fast = (
        streamed(law_at((30.0, 0.0)), ball_at((30.0, 0.0), pull=(200.0, 0.0), level=(40.0, 0.0), fades=v / 2.5), 2.0)[
            -1
        ]
        for v in (0.1, 150.0)
    )
    assert slow[0] < -195.0 and np.allclose(fast, (-40.0, 0.0), atol=0.5)


def test_a_ball_that_rocks_in_a_pit_is_pushed_ever_harder_until_it_gets_out() -> None:
    """The felt of a tennis ball holds it to a few mm while it still moves, so it does not lie: 20 mm off its target it rocks by 2 mm at 3 Hz, then rolls."""

    def leans(rolls_from: float) -> list[float]:
        law = law_at()
        out: list[float] = []
        for i in range(int(1.2 / DT)):
            t = i * DT
            x = 20.0 + 2.0 * math.sin(6 * math.pi * t) - 60.0 * max(0.0, t - rolls_from)
            out.append(-float(law(t, ball_at((x, 0.0), drag=113.0))[4]))
        return out

    rocks, rolls = leans(9.0), leans(0.0)
    turn = int(1 / 3 / DT)
    assert np.mean(rocks[-turn - 1 :]) > 2 * np.mean(rocks[:turn]) > 2.0, "deg: it leans on, on the same place"
    assert max(rolls) < max(rocks) / 2, "one that is on its way is not pushed"


def test_a_ball_in_a_pit_is_never_pushed_past_what_the_plate_can_take_back_nor_from_before_it_was_lost() -> None:
    law, est = law_at(), no_ball()
    asked: list[float] = []
    for i in range(int(2.0 / DT)):
        t = i * DT
        est = ball_at(
            (20.0 + 2.0 * math.sin(6 * math.pi * t), 0.0), (12 * math.pi * math.cos(6 * math.pi * t), 0.0), drag=113.0
        )
        law(t, est)
        asked.append(math.hypot(*law.a) / law.most(est["pos"][0], 0.0, est))
    assert 0.8 < max(asked[-400:]) < 1.05
    assert law.push > 0.0
    law(2.0, est | {"ok": False})
    law(2.0 + DT, est)
    assert law.push == 0.0, "found where it was lost: it has not been held there yet"


def test_a_ball_that_rolls_there_is_not_left_to_itself_unless_its_drag_stops_it_there() -> None:
    slow, fast = (streamed(law_at(), ball_at((2.0, 0.0), (v, 0.0), drag=113.0), 1.0)[-1] for v in (15.0, 60.0))
    assert np.allclose(slow, 0.0, atol=0.5) and fast[0] < -150.0
    free = streamed(law_at(), ball_at((2.0, 0.0), (15.0, 0.0), drag=2.0), 1.0)[-1]
    assert free[0] < -50.0, "nothing stops this one"
    heavy = streamed(law_at(), ball_at((-6.0, 0.0), (90.0, 0.0), drag=900.0), 1.0)[-1]
    assert abs(heavy[0]) > 150.0, "too fast to be left to a drag that is only guessed"


def test_a_ball_that_lies_farther_off_than_a_test_allows_is_pushed() -> None:
    a = streamed(law_at(), ball_at((12.0, 0.0), drag=113.0, lies=True), 0.5)[-1]
    assert a[0] < -400.0


def test_a_ball_held_elsewhere_is_pushed_harder_and_harder_but_never_past_what_the_plate_can_take_back() -> None:
    law, est = law_at((60.0, 0.0)), ball_at(drag=113.0, lies=True)
    a = streamed(law, est, 3.0)
    push = a[-1, 0] - 113.0  # (what is left of it once the ball rolls)
    assert np.all(np.diff(a[:, 0]) > -1e-9) and np.allclose(a[:, 1], 0.0, atol=1e-6)
    x, v, t, back = 0.0, 0.0, 0.0, math.inf
    # loose, under a plate that turns back as fast as it can once the ball is seen to roll and its shaper has let it
    while v >= 0.0:
        if x >= OFF_MM and back == math.inf:
            back = t + 2 / law.omega
        x, v, t = x + v * 1e-3, v + (push - law.w_cap * max(t - back, 0.0)) * 1e-3, t + 1e-3
    assert x - 60.0 == pytest.approx(PAST_MM, abs=1.0)


def test_a_push_that_is_held_back_does_not_grow_behind_it() -> None:
    """After however long: what has grown behind the bound would be there still when the bound has long let go."""
    law = law_at((60.0, 0.0))
    streamed(law, ball_at(drag=113.0, lies=True), 1.0)
    first = law.push
    for i in range(800, 4800):
        law(i / 800, ball_at(drag=113.0, lies=True))
    assert law.push == pytest.approx(first, abs=20.0)


def test_a_ball_that_is_held_is_pushed_no_farther_off_the_plates_level_whatever_its_pull_is_taken_for() -> None:
    level = np.array([80.0, 30.0])
    most, wrong = (
        np.hypot(
            *(streamed(law_at((60.0, 0.0)), ball_at(drag=113.0, lies=True, pull=pull, level=level), 3.0)[-1] + level)
        )
        for pull in (level, (-900.0, 0.0))
    )
    assert wrong == pytest.approx(most, abs=1.0)
    flat = streamed(law_at((60.0, 0.0)), ball_at(drag=113.0, lies=True), 3.0)[-1]
    assert most == pytest.approx(np.hypot(*flat), abs=1.0), "and that is as far as on a level plate"


def test_the_push_grows_by_the_time_not_by_the_ticks() -> None:
    held = ball_at(drag=113.0, lies=True)
    pushes: list[float] = []
    for dt in (1 / 800, 1 / 200):
        law = law_at((16.0, 0.0))
        streamed(law, held, 0.1, dt)
        pushes.append(law.push)
    assert pushes == pytest.approx([PUSH * 0.1] * 2, rel=0.06)


def test_on_a_path_the_push_goes_by_how_far_behind_the_ball_is_not_by_where_the_path_ends() -> None:
    """The ball is held at the path's end, and the path's point goes round 40 mm from it."""
    law, held = Balancer(0.55, PIVOT, 19.5), ball_at((0.0, 0.0), drag=113.0, lies=True)
    law.shape(18.5, 4700.0)
    law.set_path(path("circle", 40.0, 6.0, 1.0, 30.0), 0.0)
    a = np.hypot(*streamed(law, held, 5.0)[-1])
    at = law_at((40.0, 0.0))
    assert a == pytest.approx(np.hypot(*streamed(at, held, 5.0)[-1]), rel=0.03)


def test_a_bump_is_answered_gently_by_a_ball_near_its_path_and_firmly_by_one_far_off_it_or_just_begun() -> None:
    def answer(off: float, since: float, until: float) -> float:
        """mm/s² rms of tilt that a 15 mm/s flutter at 3 Hz calls for, on a ball `off` mm beside its path."""
        leans: list[NDArray[np.float64]] = []
        for bump in (0.0, 15.0):
            law = Balancer(0.55, PIVOT, 19.5)
            law.shape(18.5, 4700.0)
            law.set_path(way := path("circle", 40.0, 6.0, 1.0, 30.0), 0.0)
            seen: list[float] = []
            for t in np.arange(0.0, until, 1 / 400):
                r, v, _ = way.at(t)
                law(t, ball_at(r + [off, 0.0], v + bump * math.sin(6 * math.pi * t)))
                seen.append(float(law.a[0]))
            leans.append(np.array(seen[int(since * 400) :]))
        return float(np.std(leans[1] - leans[0]))

    firm = answer(20.0, 9.0, 11.0)
    assert answer(4.0, 9.0, 11.0) < 0.8 * firm
    assert answer(4.0, 0.0, 1.0) == pytest.approx(answer(20.0, 0.0, 1.0), rel=0.05)


def test_a_way_that_waits_for_a_ball_does_not_make_the_push_on_it_smaller() -> None:
    """The ball is as far from where it is to rest, though the point it is led by stands close ahead of it."""
    led, told = Balancer(0.55, PIVOT, 19.5), law_at((60.0, 0.0))
    led.shape(18.5, 4700.0)
    led.set_target((60.0, 0.0))
    waits, steps = (streamed(law, ball_at(drag=113.0, lies=True), 4.0)[-1, 0] for law in (led, told))
    assert led.way is not None and waits == pytest.approx(steps, rel=0.02)


def test_the_push_starts_anew_with_each_ball_that_is_held() -> None:
    law = law_at((25.0, 0.0))
    streamed(law, ball_at(drag=113.0, lies=True), 0.2)
    assert law.push > 300.0
    law(0.21, ball_at((1.0, 0.0), (20.0, 0.0), drag=113.0))
    assert law.push == 0.0


def test_a_ball_held_elsewhere_is_left_alone_while_no_frame_shows_it() -> None:
    """It may have come loose since: a push that goes on growing would find it far past its place."""
    law, pull = law_at((60.0, 0.0)), np.array([90.0, -40.0])
    streamed(law, ball_at(pull=pull, drag=113.0, lies=True), 0.5)
    assert law.a[0] > 300.0
    unseen = ball_at(pull=pull, drag=113.0, lies=True, seen=0.5)
    for i in range(400, 1000):
        law(i / 800, unseen)
    assert np.allclose(law.a, -pull, atol=1.0) and law.push == 0.0


def test_a_way_waits_for_a_ball_that_friction_holds_but_a_path_and_a_throw_do_not() -> None:
    law = Balancer(0.55, PIVOT, 19.5)
    law.shape(18.5, 4700.0)
    held = ball_at(drag=113.0, lies=True)
    law.set_target((60.0, 0.0))
    streamed(law, held, 4.0)
    assert law.way is not None and law.way.duration < 1.5
    behind = float(law.way.at(4.0 - law.way_t0)[0][0])
    assert BEHIND_MM[0] < behind <= BEHIND_MM[1]
    law.reset(0.0)
    law.set_path(path("circle", 60.0, 4.0, 3.0, 12.0), 0.0)
    streamed(law, held, 4.0)
    assert law.way_t0 == 0.0
    law.reset(0.0)
    law.throw((20.0, 0.0), (400.0, 0.0))
    law(0.0, held)
    streamed(law, ball_at((0.0, 0.5), drag=113.0, lies=True), 0.3)  # (as frames say: not quite on its line)
    assert law.way is not None and law.way.thrown and law.way_t0 == 0.0 and law.push == 0.0
    assert law.a[0] > 900.0  # (mm/s²: as its speed asks, more than a ball that lies 20 mm off its place is pushed with)


def test_a_ball_held_on_its_way_and_told_elsewhere_starts_from_where_it_lies_with_no_push_left() -> None:
    law, held = Balancer(0.55, PIVOT, 19.5), ball_at(drag=113.0, lies=True)
    law.shape(18.5, 4700.0)
    law.set_target((60.0, 0.0))
    streamed(law, held, 1.0)
    way, push = law.way, law.push
    assert way is not None and way.at(1.0 - law.way_t0)[1][0] > 100.0 and push > 200.0
    law.set_target((60.0, 0.0))
    law(1.0, held)
    assert law.way is way and law.push >= push  # (the same target told again)
    law.set_target((-60.0, 0.0))
    law(1.001, held)
    assert law.way is not None and np.allclose(law.way.at(0.0), 0.0) and law.push < 10.0


def test_a_target_told_again_and_again_a_little_beside_does_not_leave_a_held_ball_alone() -> None:
    law, held = Balancer(0.55, PIVOT, 19.5), ball_at(drag=113.0, lies=True)
    law.shape(18.5, 4700.0)
    for i in range(20):
        law.set_target((60.0, 2.0 * (i % 2)))
        for k in range(80):
            law((80 * i + k) / 800, held)
    assert law.push > 300.0 and law.a[0] > 500.0


@pytest.mark.parametrize("behind, share", [(4.0, 1.0), (10.0, 0.5), (15.0, 0.0)])
def test_the_next_way_starts_as_fast_as_the_ball_kept_up_with_the_last(behind: float, share: float) -> None:
    law = Balancer(0.55, PIVOT, 19.5)
    law.shape(18.5, 4700.0)
    law.set_target((60.0, 0.0))
    law(0.0, ball_at())
    assert law.way is not None
    at, asked, _ = law.way.at(0.4)
    law.set_target((-60.0, 0.0))
    law(0.4, ball_at(at - [behind, 0.0], asked))
    starts, speed, _ = law.way.at(0.0)
    assert asked[0] > 100.0 and np.allclose(starts, at) and speed[0] == pytest.approx(share * asked[0], abs=1.0)


def test_the_next_way_after_a_run_up_starts_from_where_the_ball_was_left() -> None:
    """#2086: a run-up's own point is on its line, at the speed the run-up asks: a ball a hand held 15 mm off that line, going at 80 mm/s,
    is left there. The next way goes on from where the ball was left, not from the run-up's point (30, 0) at 127 mm/s."""
    law = Balancer(0.55, PIVOT, 19.5)
    law.shape(18.5, 4700.0)
    law.throw((100.0, 0.0), (150.0, 0.0))
    law(0.0, ball_at((0.0, 0.0), (0.0, 0.0)))
    assert law.way is not None and law.way.thrown
    law(0.3, ball_at((30.0, 15.0), (80.0, 0.0)))
    law.set_target((150.0, 0.0))
    law(0.301, ball_at((30.0, 15.0), (80.0, 0.0)))
    assert law.way is not None
    starts, speed, _ = law.way.at(0.0)
    assert np.allclose(starts, [30.0, 15.0]) and np.allclose(speed, [80.0, 0.0])


def test_a_trial_may_set_the_law_and_the_estimator_and_nothing_else() -> None:
    assert trial_overrides("plan=0,uneven=100") == {"plan": 0.0, "uneven": 100.0}
    assert trial_overrides("adapt_scale=2") == {"adapt_scale": 2.0}
    assert not set(TUNABLE) & set(KF_TUNABLE)
    for bad in ("tilt_max=5", "slew=60", "omega=15", "share=0.1", "meas_mm=1", "uneven=0"):
        with pytest.raises(ValueError):
            trial_overrides(bad)


def test_the_law_turns_the_heavy_vector_by_the_way_rolled_until_it_answers() -> None:
    """mm/s²: a heavy vector pointing up (0,0,H) on a ball rolling +x has turned toward +x by the way rolled in `_late` (toward the heavy side, as the
    simulator pulls it, plant/rolling.py), and at rest it is in the pull unturned."""
    law = Balancer(K_BALL, PIVOT, 12.0, ControlSpec())
    law.shape(15.0, RATE)
    phi = 200.0 * law._late / 20.0  # pyright: ignore[reportPrivateUsage] -- _late is the prediction's horizon under test
    b = law._bias(ball_at(vel=(200.0, 0.0), heavy=(0.0, 0.0, 180.0), radius=20.0))  # pyright: ignore[reportPrivateUsage, reportUnknownMemberType] -- _bias is the law's prediction under test
    assert b[0] == pytest.approx(180.0 * math.sin(phi), rel=1e-9) and b[1] == pytest.approx(0.0, abs=1e-9), b
    at_rest = law._bias(ball_at(vel=(0.0, 0.0), heavy=(30.0, -40.0, 180.0), radius=20.0))  # pyright: ignore[reportPrivateUsage, reportUnknownMemberType] -- _bias is the law's prediction under test
    assert np.allclose(at_rest, [30.0, -40.0]), at_rest
