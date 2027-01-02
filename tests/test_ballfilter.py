"""control/estimator.py BallKF as what it is for: it tells a ball that rolls from one that friction holds, and what pulls a ball from what brakes it. The ball
here is a point on the filter's own plate, with a pull that changes with the place, a drag that turns with the way it goes, and a hold."""

import math
from collections.abc import Callable

import numpy as np
import pytest

from control.estimator import BallKF, KFSpec
from hwc.serve.machine.heard import HISTORY
from control.kfkernel import HAND_PULL

DT, FRAME = 1 / 800, 7  # s a host tick, ticks a frame (114 a second)
DRAG = 113.0  # mm/s², a tennis ball's
Vec = np.ndarray


def uneven(p: Vec) -> Vec:
    """mm/s², the pull of a ball that is not round, about as much and as steep as a tennis ball's (hw/ball.py `relief`)."""
    return 180.0 * np.array([math.sin(p[0] / 4.2), math.sin(p[1] / 4.2 + 1.0)])


def sight_error(sd: float, length: float, seed=3) -> Callable[[Vec], Vec]:
    """mm, a sighting error of `sd` per axis that is another after `length` mm of way rolled: waves over the way rolled (hw/ball.py `sight`)."""
    rng = np.random.default_rng(seed)
    k = rng.normal(0, 1.0 / length, (16, 2))
    ph = rng.uniform(0, 2 * math.pi, 16)
    amp = sd * length * math.sqrt(2.0 / 16)
    return lambda q: (amp * np.sin(k @ q + ph)) @ k


class Ball:
    """A ball seen by the filter: `tilt(t)` the acceleration the plate gives it, `pull(p)` what else does, `hold` how much of both it takes to move it."""

    def __init__(
        self,
        p=(0.0, 0.0),
        v=(0.0, 0.0),
        drag=0.0,
        hold=0.0,
        pull: Callable[[Vec], Vec] | None = None,
        noise=0.15,
        seed=0,
        odd=0.0,
        sight: Callable[[Vec], Vec] | None = None,
    ):
        """`odd`: the share of its frames that saw something else, 20 mm off this way or that. `sight`: how far off its middle the camera takes it,
        by the way it has rolled to where it is seen from."""
        self.kf, self.t = BallKF(0.55), 0.0
        self.p, self.v = np.array(p, float), np.array(v, float)
        self.drag, self.hold, self.pull = drag, hold, pull or (lambda p: np.zeros(2))
        self.noise, self.rng, self.n, self.odd = noise, np.random.default_rng(seed), 0, odd
        self.sight = sight or (lambda p: np.zeros(2))

    def seen(self, off=(0.0, 0.0)) -> None:
        self.kf.correct(self.t, self.p + off + self.sight(self.p) + self.rng.normal(0, self.noise, 2))

    def run(
        self,
        secs: float,
        tilt: Callable[[float], Vec] = lambda t: np.zeros(2),
        look: Callable[[dict], object] = lambda s: None,
        blind=False,
    ) -> None:
        for _ in range(round(secs / DT)):
            a = tilt(self.t)
            self.kf.predict(self.t, a)
            if self.n % FRAME == 0 and not blind:
                way = self.rng.uniform(0, 2 * math.pi)
                off = 20.0 * (self.rng.random() < self.odd)
                self.seen((off * math.cos(way), off * math.sin(way)))
            self.kf.predict(self.t + DT, a)
            f = a + self.pull(self.p)
            if self.v.any() or np.hypot(*f) > self.hold:
                v = self.v + f * DT
                speed, slowed = float(np.hypot(*v)), self.drag * DT
                self.v = v * (1 - slowed / speed) if speed > slowed else v * 0.0
            self.p = self.p + self.v * DT
            self.t, self.n = self.t + DT, self.n + 1
            look(self.kf.state())


@pytest.mark.parametrize(("speed", "most"), [(20.0, 75.0), (40.0, 95.0), (100.0, 145.0)])
def test_what_pulls_a_rolling_ball_is_followed_by_the_way_it_rolls(speed, most):
    """mm/s² rms. A bias that drifts with time instead (500 mm/s² per √s) is off by 100, 116 and 177; none at all by 128 to 180. Faster than this the
    frames do not show a pull that turns round every 13 mm, nor does the ball feel it."""
    b = Ball(v=(speed, 0.0), drag=DRAG, pull=uneven)
    off = []
    b.run(
        3.0,
        lambda t: np.array([DRAG, 0.0]) + 8 * (np.array([speed, 0.0]) - b.v),
        lambda s: off.append(s["bias"] - uneven(b.p) + DRAG * b.v / max(np.hypot(*b.v), 1e-9)),
    )
    assert math.sqrt(np.mean(np.square(off[400:])) * 2) < most


@pytest.mark.parametrize(("pull", "most"), [(None, 6.0), (uneven, 88.0)])
def test_how_uneven_a_ball_is_is_found_as_it_rolls(pull, most):
    """mm/s² rms per axis that the pull of its places is off by after 4 s round a circle: 4 of a smooth ball (12 when every ball is taken for the most uneven)
    and 80 of one as uneven as a tennis ball (100 when every ball is taken for a smooth one)."""
    b = Ball(v=(60.0, 0.0), drag=DRAG, pull=pull, noise=0.05)
    off: list[Vec] = []

    def tilt(t: float) -> Vec:
        return np.array([DRAG, 0.0]) + 8 * (60.0 * np.array([math.cos(t), math.sin(t)]) - b.v)

    b.run(4.0, tilt)
    b.run(4.0, tilt, lambda s: off.append(s["pull"] - b.pull(b.p)))
    assert math.sqrt(np.mean(np.square(off))) < most


def test_the_drag_turns_with_the_ball_and_the_level_does_not():
    """To and fro on a plate that leans: what is told of the level is the lean, and what brakes the ball is its drag, of any ball."""
    lean = np.array([120.0, -90.0])
    for drag in (0.0, DRAG):
        b = Ball(v=(100.0, 0.0), drag=drag, pull=lambda p: lean)
        b.run(6.0, lambda t, b=b: -lean - 9 * (b.p - [40 * math.sin(3 * t), 40 * math.cos(2 * t)]) - 4 * b.v)
        s = b.kf.state()
        assert s["drag"] == pytest.approx(drag, abs=30.0) and np.hypot(*(s["level"] - lean)) < 50.0, (drag, s)


@pytest.mark.parametrize("drag", [60.0, DRAG, 250.0])
def test_a_ball_that_its_own_drag_stops_tells_it(drag):
    """Rolled this way and that and left to come to rest: it stops as a ball in a hand does, but slows down as a ball."""
    b = Ball(drag=drag, hold=drag)
    for way in (0.0, 2.0, 4.0):
        b.v = 150.0 * np.array([math.cos(way), math.sin(way)])
        b.run(150.0 / drag + 0.5)
    s = b.kf.state()
    assert s["lies"] and s["drag"] == pytest.approx(drag, abs=40.0), s


@pytest.mark.parametrize("noise", [0.05, 0.3])
def test_a_ball_that_is_held_is_known_to_lie_and_the_tilt_it_does_not_follow_is_no_pull(noise):
    b = Ball(v=(60.0, 0.0), drag=DRAG, hold=400.0, noise=noise)
    b.run(0.9)
    assert b.v[0] == 0.0 and b.kf.lies
    s = b.kf.state()
    lain = []
    b.run(
        1.5,
        lambda t: np.array([250.0 * (t - 0.9), 0.0]),
        lambda s: lain.append((s["lies"], *s["pull"], *(s["pos"] - b.p))),
    )
    ok, *rest = np.array(lain).T
    assert ok.all() and np.allclose(rest[:2], np.array([s["pull"]]).T) and np.abs(rest[2:]).max() < 3 * noise + 0.1


def test_a_ball_that_comes_loose_is_rolling_within_a_millimetre_or_two():
    b = Ball(v=(60.0, 0.0), drag=DRAG, hold=400.0)
    b.run(0.9)
    at, told = b.p.copy(), []
    b.run(
        1.0,
        lambda t: np.array([450.0 if t > 1.0 else 0.0, 0.0]),
        lambda s: told.append((math.dist(b.p, at), s["lies"], *(s["vel"] - b.v))),
    )
    gone, lies, ex, ey = np.array(told).T
    k = int(np.argmin(lies))
    assert 0.3 < gone[k] < 3.0, gone[k]
    assert np.hypot(ex, ey)[k + 80 :].max() < 25.0, "and its speed is known a tenth of a second on"


def test_a_ball_that_turns_round_fast_does_not_lie():
    """Its frames of the last tenth of a second show no speed on the whole, and it is off again."""
    b = Ball(v=(60.0, 0.0), drag=DRAG, hold=DRAG)
    b.run(1.0, lambda t: DRAG * b.v / max(float(np.hypot(*b.v)), 1e-9))
    lies = []
    b.run(0.3, lambda t: np.array([-700.0, 0.0]), lambda s: lies.append(s["lies"]))
    assert b.v[0] < -60.0 and not any(lies)


@pytest.mark.parametrize("drag", [4.0, DRAG])
def test_what_friction_is_known_to_hold_a_ball_is_told(drag):
    """One that rolls almost freely comes to rest on a level plate too: nothing but the plate keeps it there."""
    b = Ball(v=(60.0, 0.0), drag=drag)
    b.run(8.0, lambda t: -9 * (b.p - [40 * math.sin(3 * t), 40 * math.cos(2 * t)]) - 4 * b.v)
    b.run(2.0, lambda t: -4 * b.v)
    b.run(0.6)
    s = b.kf.state()
    assert s["holds"] == (drag == DRAG) and (s["lies"] or drag != DRAG), s


def test_a_ball_that_creeps_does_not_lie():
    """Slower than a frame's noise, each frame alone says that it lies."""
    b = Ball(drag=DRAG)
    b.run(0.5)
    assert b.kf.lies
    b.v = np.array([6.0, 0.0])
    lies = []
    b.run(1.0, lambda t: DRAG * b.v / max(float(np.hypot(*b.v)), 1e-9), lambda s: lies.append(s["lies"]))
    assert not all(lies[: round(0.4 / DT)])


@pytest.mark.parametrize("drag", [0.0, 6.0])
def test_a_ball_that_only_turns_round_does_not_lie(drag):
    """One that rolls almost freely is slow for a moment at each end of its swing: held there, the plate would let it go."""
    b = Ball(p=(8.0, 0.0), drag=drag)
    lies = []
    b.run(4.0, lambda t: -25.0 * b.p, lambda s: lies.append(s["lies"]))
    assert not any(lies[800:])


@pytest.mark.parametrize("hidden", [0.0, 0.05], ids=["seen again", "hidden"])
@pytest.mark.parametrize("mm", [4.0, 30.0, 100.0])
@pytest.mark.parametrize("v", [0.0, 80.0], ids=["lies", "rolls"])
def test_one_frame_that_saw_something_else_is_forgotten_with_the_next_or_without(mm, v, hidden):
    def after(off) -> dict:
        b = Ball(v=(v, 0.0), drag=DRAG if v == 0 else 0.0)
        b.run(1.0)
        b.run((FRAME - b.n % FRAME) * DT)
        b.kf.predict(b.t, np.zeros(2))
        b.seen(off)
        b.kf.predict(b.t + DT, np.zeros(2))
        b.t, b.n, b.p = b.t + DT, b.n + 1, b.p + b.v * DT
        b.run(hidden or FRAME * DT, blind=hidden > 0)
        return b.kf.state()

    was, now = after((0.0, 0.0)), after((mm, 0.0))
    assert np.hypot(*(now["pos"] - was["pos"])) < 0.2 + 8.0 * hidden
    assert np.hypot(*(now["vel"] - was["vel"])) < 5.0 + 25.0 * hidden
    assert now["lies"] == was["lies"] and np.hypot(*(now["pull"] - was["pull"])) < 45.0


@pytest.mark.parametrize("share", [0.1, 0.3])
@pytest.mark.parametrize("v", [0.0, 80.0], ids=["lies", "rolls"])
def test_frames_that_saw_something_else_are_not_noise_and_do_not_move_the_ball(share, v):
    """However many they are, short of most of them. A mean of what they scatter grows without end from one in 16 on, and with it what the filter calls still."""
    b, off, noise = Ball(v=(v, 0.0), drag=DRAG if v == 0 else 0.0, odd=share), [], []
    b.run(4.0, look=lambda s: (off.append(math.dist(s["pos"], b.p) if s["ok"] else 0.0), noise.append(b.kf.noise)))
    assert max(noise[800:]) < 0.3**2 and max(off[800:]) < 1.5
    assert b.kf.state()["lies"] == (v == 0)


@pytest.mark.parametrize("v", [0.0, 80.0], ids=["lies", "rolls"])
def test_a_camera_that_gets_twenty_times_worse_is_followed(v):
    """Its frames are not all odd ones: passed over, the ball would be taken to go on as it did for as long as the camera is bad."""
    b, off = Ball(v=(v, 0.0), drag=DRAG if v == 0 else 0.0), []
    b.run(1.0)
    b.noise = 3.0
    b.run(0.2)
    b.v = b.v + np.array([0.0, 60.0])
    b.drag = 0.0
    b.run(1.5, look=lambda s: off.append(math.dist(s["pos"], b.p)))
    assert math.sqrt(b.kf.noise) == pytest.approx(3.0, rel=0.4) and max(off[400:]) < 15.0


def test_two_frames_running_that_saw_the_same_other_thing_are_not_the_ball():
    b = Ball(v=(60.0, 0.0), noise=0.02)
    b.run(1.0)
    for _ in range(2):
        b.run((FRAME - b.n % FRAME) * DT)
        b.kf.predict(b.t, np.zeros(2))
        b.seen((0.0, 6.0))
        b.kf.predict(b.t + DT, np.zeros(2))
        b.t, b.n, b.p = b.t + DT, b.n + 1, b.p + b.v * DT
    b.run(FRAME * DT)
    assert abs(b.kf.state()["pos"][1]) < 0.2 and abs(b.kf.state()["vel"][1]) < 5.0


def test_a_frame_beside_the_ball_is_not_followed_and_a_knock_as_small_is():
    """REAL's camera finds the ball half a millimetre beside itself in 5 to 20 % of the frames, and back in the next one or two; the rest scatter by 0.02 mm.
    A knock of 40 mm/s has moved it as far in the second frame, and does not take it back."""
    b = Ball(v=(60.0, 0.0), noise=0.02)
    b.run(3.0)
    b.run((FRAME - b.n % FRAME) * DT)
    b.kf.predict(b.t, np.zeros(2))
    b.seen((0.0, 0.6))
    across: list[float] = []
    b.kf.predict(b.t + DT, np.zeros(2))
    b.t, b.n, b.p = b.t + DT, b.n + 1, b.p + b.v * DT
    b.run(0.3, look=lambda s: across.append(abs(s["vel"][1])))
    assert max(across) < 3.0
    b.v = b.v + np.array([0.0, 40.0])
    b.run(5 * FRAME * DT)
    assert b.kf.state()["vel"][1] > 25.0


@pytest.mark.parametrize("apart", [1e-6, 1e-4, 1e-3])
@pytest.mark.parametrize("v", [0.0, 40.0], ids=["lies", "rolls"])
def test_frames_of_nearly_one_instant_tell_no_speed(apart, v):
    """A stall of the host has several frames arrive at once, their exposures clamped to it: what they are apart is noise, not a speed."""
    b = Ball(v=(v, 0.0), drag=DRAG if v == 0 else 0.0)
    b.run(1.0)
    for i in range(3):
        b.kf.predict(b.t + (i + 1) * apart, np.zeros(2))
        b.t += apart
        b.seen((6.0, 0.0))
    assert np.hypot(*(b.kf.state()["vel"] - b.v)) < 150.0


def test_what_a_hand_holds_is_not_pulled_there():
    """A ball in a hand stands under any tilt: that is no pull of the place, and once the hand is gone the plate would lean by it."""
    b, pulls = Ball(drag=DRAG, hold=1e9), []
    b.run(0.5)
    for i in range(6):  # (it trembles: the ball lies, and rolls, and lies)
        b.p = b.p + (2.0 if i % 2 else -2.0)
        b.run(0.5, lambda t: np.array([-1500.0, 300.0]), lambda s: pulls.append(np.hypot(*(s["pull"] - s["level"]))))
    s = b.kf.state()
    assert max(pulls) <= HAND_PULL + 1e-6 and s["lies"] and np.hypot(*s["pull"]) < 300.0, s
    x = b.kf.x
    assert x is not None and not x[10:18].any(), (
        x
    )  # (#2086: the hand also forgets the slope of the place it learned; heavy 18:21 is the ball's own, re-learned from the rolls the tremble induces)


def test_the_drag_is_open_again_after_a_hand():
    """#2086: 2 s of rolling tell something of the drag; a hand may have put another ball down, so what is known of it then is what is known of any
    ball's (KFSpec.drag_sd). Judged by the certainty: rolling 0.4 s on a plate as uneven as REAL's does not tell a drag of 250 from one of 113."""
    b = Ball(v=(100.0, 0.0), drag=DRAG, seed=2)
    b.run(2.0)
    assert math.sqrt(b.kf.P[8, 8]) < 0.7 * KFSpec().drag_sd
    b.hold = 1e9
    for i in range(4):
        b.p = b.p + np.array([2.0 if i % 2 else -2.0, 0.0])
        b.run(0.5, lambda t: np.array([-1500.0, 0.0]))
    assert math.sqrt(b.kf.P[8, 8]) > 0.8 * KFSpec().drag_sd


def test_a_ball_that_a_hand_carries_is_not_pulled_by_more_than_any_place_does():
    """It goes at the hand's speed against the tilt."""
    b, pulls = Ball(v=(60.0, 0.0), pull=lambda p: np.array([1500.0, 0.0])), []
    b.run(1.0, lambda t: np.array([-1500.0, 0.0]), lambda s: pulls.append(np.hypot(*(s["pull"] - s["level"]))))
    assert max(pulls) <= HAND_PULL + 1e-6


def test_a_ball_that_a_hand_brought_on_shows_the_level_once_it_rolls():
    """The first that is seen of the ball is a hand that carries it 71 mm in and trembles, on a base 2.1 deg off level. A second after it is let go the level is
    known, to 105 mm/s² on average: what the hand taught before it showed is not held on to."""
    secs, off = 0.8, []
    for n, way in enumerate(np.radians([0.0, 70.0, 140.0, 210.0, 280.0] * 2)):
        out, side = np.array([math.cos(way), math.sin(way)]), np.array([-math.sin(way), math.cos(way)])
        for lean in 232.0 * np.array([[1.0, 0.0], [-0.5, 0.87], [-0.5, -0.87]]):
            b = Ball(p=100.0 * out, drag=DRAG, pull=lambda p, lean=lean: lean, seed=n)
            while b.t < secs:
                q, w = b.t / secs, 8 * math.pi
                b.v = -71.0 / secs * 6 * q * (1 - q) * out + 0.7 * w * math.cos(w * b.t) * side
                b.run(DT, lambda t, b=b: np.clip(-25.0 * b.p, -600.0, 600.0))
            b.v = np.zeros(2)
            b.run(1.0, lambda t: 400.0 * np.array([math.cos(5 * t), math.sin(5 * t)]))
            off.append(np.hypot(*(b.kf.state()["level"] - lean)))
    assert np.mean(off) < 105.0, off


def test_a_place_tells_the_level_once_however_often_the_ball_stops_there():
    """mm/s². Nudged 2 mm this way and that where 200 pull it, ten times: that is still one place, and what it says of the level stays as wrong as at first."""
    off = []
    for seed, way in enumerate(np.radians([0.0, 100.0, 200.0, 300.0])):
        there = 200.0 * np.array([math.cos(way), math.sin(way)])
        b = Ball(drag=DRAG, hold=DRAG, pull=lambda p, there=there: there, seed=seed)
        off.append([])
        for i in range(10):
            b.v = 20.0 * (-1) ** i * np.array([math.cos(way), math.sin(way)])
            b.run(0.9, lambda t, there=there: -there)
            assert b.kf.lies
            off[-1].append(np.hypot(*b.kf.state()["level"]))
    assert np.mean([o[-1] for o in off]) < np.mean([o[0] for o in off]) + 20.0, off


@pytest.mark.parametrize("v", [0.0, 80.0], ids=["lay", "rolled"])
def test_a_ball_that_is_hit_goes_at_its_new_speed_from_its_first_frame_on_and_its_pull_is_not_the_hit(v):
    """Each frame more that the plate waits for costs the ball 3 mm on its way to the rail."""
    b, hit = Ball(v=(v, 0.0), drag=DRAG if v == 0 else 0.0), np.array([-300.0, 200.0])
    b.run(1.0)
    b.run((FRAME - b.n % FRAME) * DT)
    was, b.v = b.v, b.v + hit
    seen: list[tuple[dict, Vec]] = []
    b.run(0.1, look=lambda s: seen.append((s, b.p)))
    for s, p in seen[FRAME:]:  # (before that frame, none shows more than a part of the way between two)
        assert not s["lies"] and math.dist(s["pos"], p) < 3.0 and (s["vel"] - was) @ hit > 0.75 * hit @ hit, s
    s = seen[-1][0]
    assert np.hypot(*(s["vel"] - b.v)) < 40.0 and np.hypot(*s["pull"]) < 150.0, s


@pytest.mark.parametrize(
    ("before", "speed", "most"),
    [(100.0, 100.0, (35.0, 2.0)), (300.0, 300.0, (35.0, 2.0)), (0.0, 60.0, (120.0, 3.5))],
    ids=["rolls", "rolls fast", "sets off"],
)
def test_a_ball_is_followed_through_frames_that_are_held_back(before, speed, most):
    """To within `most` (mm/s, mm). As a fault of REAL's camera has them (#1999): in each 64 ms there is none for 44, then one from 38 ms before and one from 17
    before, and three in time."""
    b, off = Ball(v=(before, 0.0)), []
    b.run(0.5)
    b.v = np.array([speed, 0.0])

    def on(ticks: int) -> None:
        b.run(ticks * DT, look=lambda s: off.append((math.dist(s["vel"], b.v), math.dist(s["pos"], b.p))), blind=True)

    for _ in range(12):
        old = b.p
        on(17)
        less = b.p
        on(13)
        b.kf.correct(b.t, old)
        on(2)
        b.kf.correct(b.t, less)
        for ticks in (2, 6, 6):
            on(ticks)
            b.seen()
        on(5)
    assert (np.max(off, axis=0) < most).all(), np.max(off, axis=0)


def test_a_ball_out_of_sight_for_a_while_is_where_it_has_rolled_to():
    b = Ball(v=(80.0, 20.0))
    b.run(1.0)
    b.run(HISTORY + 0.1, blind=True)
    s = b.kf.state()
    assert math.dist(s["pos"], b.p) < 4.0 and not s["lies"]
    b.run(0.1)
    assert math.dist(b.kf.state()["pos"], b.p) < 0.5


def test_a_ball_that_lay_and_was_out_of_sight_is_pulled_as_the_plate_that_holds_it_leans():
    tilt = np.array([-500.0, 0.0])
    b = Ball(drag=DRAG, hold=DRAG, pull=lambda p: -tilt)
    b.run(1.0, lambda t: tilt)
    b.run(3 * HISTORY, lambda t: tilt, blind=True)
    b.p = b.p + [2.0, 0.0]  # (it crept)
    b.run(FRAME * DT, lambda t: tilt)
    s = b.kf.state()
    assert np.hypot(*(s["pull"] + s["heavy"][:2] + tilt)) < DRAG / 2, s  # (what the law leans against)


def test_a_frame_exposed_within_a_stalled_tick_is_taken_on_by_the_rest_of_it_only():
    b = Ball(v=(200.0, 0.0), noise=0.0)
    b.run(1.0)
    b.kf.predict(b.t + 0.03, np.zeros(2))
    for in_it in (0.005, 0.0125, 0.02):
        b.kf.correct(b.t + in_it, b.p + in_it * b.v)
        assert abs(b.kf.state()["pos"][0] - (b.p[0] + 200.0 * 0.03)) < 0.5
    for i in range(1, 40):  # (until no frame can come any more from within that tick)
        b.kf.predict(b.t + 0.03 + 0.01 * i, np.zeros(2))
    now = b.t + 0.03 + 0.39
    b.kf.correct(now, b.p, blur=1e9)  # (it tells nothing: what is left is what the ones before say)
    assert abs(b.kf.state()["pos"][0] - (b.p[0] + 200.0 * (now - b.t))) < 1.5


def test_the_level_outlives_the_ball_that_showed_it():
    lean = np.array([120.0, -90.0])
    b = Ball(v=(100.0, 0.0), pull=lambda p: lean)
    b.run(4.0, lambda t: -lean - 9 * (b.p - [40 * math.sin(3 * t), 40 * math.cos(2 * t)]) - 4 * b.v)
    level = b.kf.state()["level"]
    b.kf.restart()
    assert not b.kf.state()["ok"] and np.array_equal(b.kf.state()["level"], level)
    b.p, b.v = np.array([-60.0, 0.0]), np.zeros(2)
    b.run(0.02)
    assert np.hypot(*(b.kf.state()["pull"] - lean)) < 60.0, "the next ball starts by it"


def test_the_covariance_stays_one_through_whatever_happens():
    """Stalled ticks, losses, hits, a ball that lies and one that flies off: symmetric, no negative variance, nothing that is not a number."""
    rng = np.random.default_rng(5)
    kf, t, p, v = BallKF(0.55), 0.0, np.zeros(2), np.zeros(2)
    lain = 0
    for i in range(6000):
        dt = float(rng.choice([0.00125, 0.0025, 0.03, 0.12], p=[0.9, 0.08, 0.015, 0.005]))
        a = rng.normal(0, 600, 2) if (i // 800) % 2 else np.zeros(2)
        t += dt
        kf.predict(t, a)
        v = v + a * dt if a.any() else v * 0.9
        if rng.random() < 0.002:
            v = v + rng.normal(0, 400, 2)
        p = p + v * dt
        if rng.random() < 0.15:
            kf.correct(
                t - rng.uniform(0, 0.03),
                p + rng.normal(0, 0.2, 2) + (rng.normal(0, 60, 2) if rng.random() < 0.02 else 0),
            )
        s, P = kf.state(), kf.P
        lain += bool(s.get("lies"))
        assert all(np.isfinite(x).all() for x in s.values()) and np.isfinite(P).all()
        if kf.x is not None and i % 10 == 0:
            size = np.sqrt(np.diag(P)) + 1e-12
            C = P / np.outer(size, size)
            assert np.allclose(C, C.T, atol=1e-6) and np.linalg.eigvalsh((C + C.T) / 2)[0] > -1e-6
    assert 500 < lain < 5500


def test_the_numbers_a_kernel_is_given_are_all_it_reads():
    """x and P now are those of the last frame and the inputs since: a frame of another time leaves nothing behind."""
    b = Ball(v=(50.0, 0.0))
    b.run(0.5)
    b.run(0.05, blind=True)
    for first, late in ((b.seen, 1e-3), (lambda: b.run(2 * HISTORY, blind=True), HISTORY + 0.01)):
        first()
        x = b.kf.state()["pos"].copy()
        b.kf.correct(b.t - late, b.p + 3.0)
        assert np.array_equal(b.kf.state()["pos"], x)


@pytest.mark.parametrize(
    ("speed", "way", "sd", "most"),
    [
        (30.0, 1.0, 0.0, 1.6),
        (100.0, 1.0, 0.0, 2.0),
        (30.0, 1.0, 0.2, 7.7),
        (50.0, 1.0, 0.2, 8.7),
        (100.0, 3.0, 0.2, 9.2),
    ],
)
def test_a_ball_seen_off_its_middle_is_not_read_as_faster_or_slower(speed, way, sd, most):
    """mm/s, rms of the speed told less the true one, over the last 3 s of three even rolls. `sd` (mm, per axis) and `way` (mm) of the error: a capsule-toy
    ball's, and one that changes more slowly. With an error taken for new in every frame it is 8.0, 9.3 and 10.0; a ball that has none is told as well."""
    off = []
    for seed in range(3):
        error = sight_error(sd, way, seed + 3) if sd else None
        b = Ball(v=(speed, 0.0), drag=DRAG, noise=0.05, seed=seed, sight=error)
        told = []

        def look(s, b=b, told=told):
            if s["ok"]:
                told.append(s["vel"] - b.v)

        b.run(4.0, lambda t: np.array([DRAG, 0.0]), look)
        off += told[round(1.0 / DT) :]
    assert math.sqrt(np.mean(np.sum(np.square(off), axis=1))) < most


def _rot(th: Vec) -> Vec:
    """The rotation (3, 3) by the vector `th` rad (Rodrigues)."""
    phi = float(np.linalg.norm(th))
    if phi == 0.0:
        return np.eye(3)
    x = th / phi
    K = np.array([[0.0, -x[2], x[1]], [x[2], 0.0, -x[0]], [-x[1], x[0], 0.0]])
    return np.eye(3) + math.sin(phi) * K + (1 - math.cos(phi)) * (K @ K)


class HeavyBall:
    """A ball seen by the filter whose centre of mass is off its middle: `h` (mm/s², 3,) turns exactly with the ball (ω = z × v/r, no spin) and the acceleration gains h[:2]
    (plant/rolling.py `heavy`: g·d_h/(r(1+k)) toward the heavy side). Drag as in `Ball`; `pit`: the pull of the place it is at."""

    def __init__(self, h=(0.0, 0.0, 0.0), r=33.5, drag=DRAG, noise=0.15, seed=0, p=(0.0, 0.0), v=(0.0, 0.0)):
        self.kf, self.t = BallKF(0.55, KFSpec(), radius_mm=r), 0.0
        self.p, self.v = np.array(p, float), np.array(v, float)
        self.h, self.R, self.r, self.drag, self.pit = np.array(h, float), np.eye(3), r, drag, np.zeros(2)
        self.noise, self.rng, self.n, self.way, self.hold = noise, np.random.default_rng(seed), 0, 0.0, 0.0

    def step(self, tilt) -> None:
        a = np.asarray(tilt, float)
        self.kf.predict(self.t, a)
        if self.n % FRAME == 0:
            self.kf.correct(self.t, self.p + self.rng.normal(0, self.noise, 2), radius=self.r)
        self.kf.predict(self.t + DT, a)
        f = a + self.h[:2] + self.pit
        if (
            self.v.any() or float(np.hypot(*f)) > self.hold
        ):  # (held by a hand: it does not move under the tilt, as in `Ball`)
            v = self.v + f * DT
            speed, slowed = float(np.hypot(*v)), self.drag * DT
            self.v = v * (1 - slowed / speed) if speed > slowed else v * 0.0
        self.p = self.p + self.v * DT
        self.way += float(np.hypot(*self.v)) * DT
        step_rot = _rot(np.array([-self.v[1], self.v[0], 0.0]) * DT / self.r)
        self.R, self.h = step_rot @ self.R, step_rot @ self.h
        self.t, self.n = self.t + DT, self.n + 1

    def run(self, secs: float, tilt) -> None:
        for _ in range(round(secs / DT)):
            self.step(tilt(self))

    def roll_on(self, secs: float, tilt) -> None:
        """The truth rolls on `secs` with no frame told the filter: a host stalled, the plate holding its tilt."""
        for _ in range(round(secs / DT)):
            a = np.asarray(tilt(self), float)
            v = self.v + (a + self.h[:2]) * DT
            speed, slowed = float(np.hypot(*v)), self.drag * DT
            self.v = v * (1 - slowed / speed) if speed > slowed else v * 0.0
            self.p = self.p + self.v * DT
            self.way += float(np.hypot(*self.v)) * DT
            step_rot = _rot(np.array([-self.v[1], self.v[0], 0.0]) * DT / self.r)
            self.R, self.h = step_rot @ self.R, step_rot @ self.h
            self.t, self.n = self.t + DT, self.n + 1


def _circle(b: HeavyBall, t0: float, radius=120.0, w=1.2) -> Vec:
    """The tilt that holds `b` on a circle (oracle: it knows the ball's own pull and cancels it; the filter is told the tilt and must find the pull from the frames)."""
    ph = w * (b.t - t0)
    pref = radius * np.array([math.cos(ph), math.sin(ph)])
    vref = radius * w * np.array([-math.sin(ph), math.cos(ph)])
    aref = -radius * w * w * np.array([math.cos(ph), math.sin(ph)])
    speed = max(float(np.hypot(*vref)), 1e-9)
    return aref + DRAG * vref / speed - b.h[:2] - 6.0 * (b.p - pref) - 3.5 * (b.v - vref)


def _on_circle(h, seed=0) -> HeavyBall:
    return HeavyBall(h=h, seed=seed, p=(120.0, 0.0), v=(0.0, 144.0))


def test_the_heavy_vector_is_found_over_turns_and_said_half_a_turn_ahead():
    """mm/s². |h| ≈ 200 (a soft baseball's 247, 12-27) against a place pull that can hold the same force for 2.5 mm: the filter's h is within 130 of the truth after the ball has rolled two turns of itself (2πr of way each), within 100 after four, and turned by the next half turn's rolling it is still within 100 of the truth then — the turn is exact, the finding is over way."""
    b = _on_circle((120.0, 60.0, -150.0))
    snaps = []
    for _ in range(round(8.0 / DT)):
        b.step(_circle(b, 0.0))
        s = b.kf.state()
        if s["ok"]:
            snaps.append((b.way, s["heavy"].copy(), b.h.copy(), b.R.copy()))
    turn = 2 * math.pi * b.r
    for turns, most in ((2, 130.0), (4, 100.0)):
        at = next(x for x in snaps if x[0] >= turns * turn)
        assert float(np.linalg.norm(at[1] - at[2])) < most, (turns, at)
    first = next(x for x in snaps if x[0] >= 4 * turn)
    half = next(x for x in snaps if x[0] >= 4 * turn + math.pi * b.r)
    said = half[3] @ first[3].T @ first[1]
    assert float(np.linalg.norm(said - half[2])) < 100.0, (said, half[2])


@pytest.mark.parametrize(("secs", "hand", "most"), [(0.04, False, 40.0), (0.15, True, 130.0)])
def test_a_deep_pit_does_not_make_a_heavy_ball_forget_its_heavy_side(secs, hand, most):
    """mm/s², a pull of 4000 on a ball known for a smooth one: a pit is not taken for a hand, and leaves the heavy vector as it was (12 off; 100 where every ball
    is taken for the most uneven). A pull no pit has for so long is a hand's (`kfkernel._not_its_own`), and what a hand has turned faces anew: about 120 off
    (forgotten: 190; facing as it did before: 330), and as open as any ball's."""
    b = _on_circle((120.0, 60.0, -150.0))
    b.run(8.0, lambda ball: _circle(ball, 0.0))
    b.pit = np.array([4000.0, 0.0])
    b.run(secs, lambda ball: _circle(ball, 0.0))
    b.pit = np.zeros(2)
    open_ = 0.0
    for _ in range(round(0.1 / DT)):
        b.step(_circle(b, 0.0))
        open_ = max(open_, b.kf.P[18, 18])
    assert (open_ > 0.9 * KFSpec().heavy_sd ** 2) == hand, open_
    assert float(np.linalg.norm(b.kf.state()["heavy"] - b.h)) < most, (b.kf.state(), b.h)


def test_a_round_ball_learns_no_heavy_vector():
    """mm/s²: a ball with none (a tennis ball's ~35 is nothing, 12-27) is told no heavy vector worth the name, however it rolls."""
    b = _on_circle((0.0, 0.0, 0.0), seed=1)
    b.run(3.0, lambda ball: _circle(ball, 0.0))
    assert float(np.linalg.norm(b.kf.state()["heavy"])) < 45.0, b.kf.state()


def test_a_new_ball_forgets_the_heavy_vector():
    """The next ball is told no heavy vector and no surer than any ball's: the filter is restarted (host/session/modes.py Balance does as much for a ball swapped)."""
    b = _on_circle((120.0, 60.0, -150.0))
    b.run(2.0, lambda ball: _circle(ball, 0.0))
    assert float(np.linalg.norm(b.kf.state()["heavy"])) > 50.0, b.kf.state()
    b.kf.restart()
    kept_t = b.kf.t
    other = _on_circle((0.0, 0.0, 0.0), seed=7)
    other.kf, other.t = b.kf, kept_t + 0.05
    other.kf.predict(other.t, np.zeros(2))
    other.kf.correct(other.t, other.p)
    assert other.kf.P[18, 18] == pytest.approx(KFSpec().heavy_sd ** 2)
    other.run(1.5, lambda ball: _circle(ball, kept_t + 0.05))
    assert float(np.linalg.norm(other.kf.state()["heavy"])) < 45.0, other.kf.state()


def test_the_heavy_vector_turns_at_the_radius_the_sighting_was_read_with():
    """mm: a 20 mm ball (a ping-pong ball's) seen by a filter that believes in a tennis ball (33.5 mm): told 20 at every sighting, its heavy vector
    (|h| ≈ 120, its measured pull) is found over its turns, and `state` says the radius it was read with; told 33.5 after, what was learnt of heavy is
    another ball's and is forgotten. At the believed radius the vector would turn 1.67 times too slowly and not be found."""
    b = HeavyBall(h=(70.0, 40.0, -90.0), r=20.0, seed=3, p=(120.0, 0.0), v=(0.0, 144.0))
    b.kf = BallKF(
        0.55, KFSpec()
    )  # (it believes in a tennis ball; `step` tells it the sighting's radius, as Balance._read does)
    b.run(8.0, lambda ball: _circle(ball, 0.0))
    s = b.kf.state()
    assert s["radius"] == 20.0 and float(np.linalg.norm(s["heavy"] - b.h)) < 100.0, (s, b.h)
    b.kf.predict(b.t, np.zeros(2))
    b.kf.correct(b.t, b.p, radius=33.5)
    s = b.kf.state()
    assert (
        s["radius"] == 33.5
        and not np.linalg.norm(s["heavy"])
        and b.kf.P[18, 18] == pytest.approx(KFSpec().heavy_sd ** 2)
    ), s


def test_a_heavy_ball_a_hand_puts_down_after_a_round_one_is_found():
    """mm/s²: a ball learnt near-round (|h| ≈ 10) is taken up by a hand (held trembling under a hard tilt) and put down heavy (247, a soft baseball's,
    the same size): the filter finds the new pull over its turns. After the hand it is no surer of heavy than the prior; at the length learnt (a variance
    of ~30) the new pull would never be learnt."""
    b = _on_circle((10.0, 0.0, 0.0), seed=5)
    b.run(2.0, lambda ball: _circle(ball, 0.0))
    assert float(np.linalg.norm(b.kf.state()["heavy"])) < 45.0, b.kf.state()
    b.v, b.hold = np.zeros(2), 1e9
    for i in range(4):
        b.p = b.p + np.array([2.0 if i % 2 else -2.0, 0.0])
        b.run(0.5, lambda ball: np.array([-1500.0, 0.0]))
    b.hold, b.h, b.R, b.p, b.v = (
        0.0,
        np.array([0.0, 0.0, 247.0]),
        np.eye(3),
        np.array([120.0, 0.0]),
        np.array([0.0, 144.0]),
    )
    t0 = b.t
    b.run(8.0, lambda ball: _circle(ball, t0))
    assert float(np.linalg.norm(b.kf.state()["heavy"] - b.h)) < 100.0, (b.kf.state(), b.h)


def test_a_stall_of_the_host_keeps_the_covariance_and_finds_the_ball_again():
    """#2123: a longer state once lost its covariance after a stall and ended the mode. A 20 mm ball at 1000 mm/s (|h| = 247) rolls through a 2 s
    stall (one predict segment): P stays finite, symmetric and positive to rounding (the F P Fᵀ step and the told downdate are congruences), and the
    frames after find the ball again to millimetres."""
    b = HeavyBall(h=(0.0, 0.0, 247.0), r=20.0, seed=2, p=(120.0, 0.0), v=(0.0, 1000.0))
    w = 1000.0 / 120.0
    b.run(2.0, lambda ball: _circle(ball, 0.0, w=w))
    b.roll_on(2.0, lambda ball: _circle(ball, 0.0, w=w))
    b.kf.predict(b.t, np.array(_circle(b, 0.0, w=w)))
    b.kf.correct(b.t, b.p + b.rng.normal(0, b.noise, 2), radius=20.0)
    P = b.kf.P
    scale = float(np.abs(np.diag(P)).max())
    assert np.isfinite(P).all() and float(np.abs(P - P.T).max()) < 1e-12 * scale, P
    assert float(np.linalg.eigvalsh((P + P.T) / 2)[0]) > -1e-12 * scale, P
    b.run(1.5, lambda ball: _circle(ball, 0.0, w=w))
    s = b.kf.state()
    assert s["ok"] and float(np.linalg.norm(s["pos"] - b.p)) < 3.0 and np.isfinite(s["heavy"]).all(), (s, b.p)
