"""vision/still.py (#630, #638): only an outline that stayed while a ball there would have ridden the plate is the room's. The camera is the
rig's own; the plate turns about its origin, or about the balancer's pivot (control/balancer.py: just above the ball), where a ball barely moves."""

from types import SimpleNamespace

import numpy as np
import pytest

from core.rig import rig_of
from host.served.realsensor import READ_OLD_S, RealSensor
from hw.ball import BALLS
from hw.camera import Camera, Frame
from kin.crank import pose_rotation
from tests.built import home
from tests.test_realsensor import FrameMode, StubHost, runner
from vision.detect import STILL_PX
from vision.still import GAP_S, STILL_S, Still

RIG = rig_of()
CAM = Camera(RIG)
BALL = BALLS["tennis"]
R_MM = BALL.radius * 1000
HOME = home()[:3]  # the built home's translation (x, y, z): the plate's centre is moved by it, never rotated
PIVOT = (1 + BALL.k) * R_MM  # mm above the top: the balancer's
HZ = 90


def plate(deg: float, pivot: float | None = None) -> tuple[np.ndarray, np.ndarray]:
    """(R, origin) of the plate rolled by `deg`, about its origin or about `pivot` mm above its top."""
    R = pose_rotation(deg, 0.0, 0.0)
    c = np.zeros(3) if pivot is None else np.array([0.0, 0.0, CAM.plate_top + pivot])
    return R, np.asarray(RIG["platform"]["center"], float) + HOME + c - R @ c


def seen(at, R, x) -> np.ndarray:
    """The pixel of a ball resting on the plate at `at` (mm) with the plate at (R, x)."""
    return CAM.project(x + R @ np.array([*at, CAM.plate_top + R_MM]), R)


def run(poses, pixels) -> list[np.ndarray]:
    still = Still(CAM, R_MM)
    out = [still.look(k / HZ, px, *pose) for k, (pose, px) in enumerate(zip(poses, pixels, strict=True))]
    return [s for s in out if s is not None]


def tilts(hold_s: float = 3.0) -> list[float]:
    """Level, a second's ramp to 12°, held."""
    return [0.0] * HZ + list(np.linspace(0, 12, HZ)) + [12.0] * int(hold_s * HZ)


@pytest.mark.parametrize("pivot", [None, PIVOT])
@pytest.mark.parametrize("at", [(0.0, 0.0), (60.0, -40.0), (0.0, 100.0)])
def test_a_ball_riding_a_tilting_plate_is_never_a_spot(at, pivot):
    """The stuck ball of #638: under the pivot it barely moves in the image, but it moves as the plate says."""
    poses = [plate(a, pivot) for a in tilts()]
    assert run(poses, [seen(at, *p) for p in poses]) == []


@pytest.mark.parametrize("pivot", [None, PIVOT])
def test_an_outline_that_stayed_while_the_plate_tilted_is_the_rooms(pivot):
    px = seen((0.0, 0.0), *plate(0.0))
    spots = run([plate(a, pivot) for a in tilts()], [px] * len(tilts()))
    assert spots and np.allclose(spots[0], px)


def test_a_tilted_plate_that_does_not_move_proves_nothing():
    """A ball against the wall, or held by friction, on a plate that stays tilted."""
    pose = plate(10.0)
    assert run([pose] * int(5 * STILL_S * HZ), [seen((0.0, 110.0), *pose)] * int(5 * STILL_S * HZ)) == []


def test_a_jump_of_the_pose_belief_or_a_lost_sighting_proves_nothing():
    """A relabel or a lost pose found moves the believed plate in one frame, not the real one; a frame without the outline starts over."""
    px = seen((0.0, 100.0), *plate(0.0))
    jump = [plate(0.0)] * HZ + [plate(10.0)] * 3 * HZ
    assert run(jump, [px] * len(jump)) == []
    ramp = [plate(a) for a in tilts()]
    assert run(ramp, [None if k % (HZ // 2) == 0 else px for k in range(len(ramp))]) == []


def test_the_sensor_is_told_the_spot_once_it_is_proven():
    told: list[tuple] = []

    class Source:
        def spot(self, px, d_px):
            told.append((tuple(px), d_px))

    px = seen((0.0, 0.0), *plate(0.0))
    s = RealSensor(Source(), CAM, lambda: 0.0, R_MM)
    poses = [plate(a) for a in tilts()]
    for k, pose in enumerate(poses):
        s.look([Frame(k / HZ, k / HZ, px, np.full(2, np.nan), d_px=40.0)], lambda pose=pose: pose)
    assert told and told[0] == (tuple(px), 40.0)


def test_a_spot_waits_for_the_outline_to_have_stood_still_for_STILL_S():
    """The lower bound: the plate rides (ball would have moved past RIDE_PX) within the first 0.5 s, and still no spot before STILL_S since it was first seen."""
    px = seen((0.0, 0.0), *plate(0.0))
    angles = list(np.linspace(0, 10, HZ // 2)) + [10.0] * (4 * HZ)
    still = Still(CAM, R_MM)
    first = next((k / HZ for k, a in enumerate(angles) if still.look(k / HZ, px, *plate(a)) is not None), None)
    assert first is not None and STILL_S <= first < STILL_S + 2 / HZ


def test_jitter_inside_STILL_PX_is_still_and_a_step_past_it_starts_over():
    """The detector's noise on a still outline (under 1 px) keeps it still; an outline that steps 5 px each few frames is a different outline every time."""
    angles = [0.0] * 5 + list(np.linspace(0, 10, HZ // 2)) + [10.0] * (4 * HZ)
    px0 = seen((0.0, 0.0), *plate(0.0))
    wobble = [
        px0 + np.array([2.0 * (k % 2), 0.0]) for k in range(len(angles))
    ]  # 0 or 2 px from the first: within STILL_PX of it
    assert run([plate(a) for a in angles], wobble)
    walking = [
        px0 + np.array([5.0 * (k // 3 % 2), 0.0]) for k in range(len(angles))
    ]  # 5 px steps every 3 frames: never 1 s in one place
    assert run([plate(a) for a in angles], walking) == []


def test_an_outline_is_the_rooms_at_exactly_still_s_and_not_a_moment_before():
    """The edge of the second's wait (`t - t0 < STILL_S`): the ride is already past its bound (3° is 12 px), only the time decides."""
    px = seen((0.0, 0.0), *plate(0.0))

    def at(t: float):
        still = Still(CAM, R_MM)
        for k in range(
            int((t - GAP_S / 2) / (GAP_S / 2)) + 1
        ):  # (looks as a camera gives them: no gap to start over at)
            still.look(k * GAP_S / 2, px, *plate(0.0))
        still.look(t - 0.02, px, *plate(1.5))  # (in two steps: one of 3° would be a jump of the belief, past JUMP_PX)
        return still.look(t, px, *plate(3.0))

    assert at(STILL_S - 1e-3) is None
    assert at(STILL_S) is not None


def test_a_gap_between_looks_starts_the_wait_over():
    """camd silent, or the plate unknown: what moved meanwhile is not known, so the second before it proves nothing (#666)."""
    px = seen((0.0, 0.0), *plate(0.0))
    still = Still(CAM, R_MM)
    for k in range(HZ // 2):
        still.look(k / HZ, px, *plate(0.0))
    late = [still.look(2.0 + k / HZ, px, *plate(3.0 * min(k / HZ, 1.0))) for k in range(2 * HZ)]
    first = next((2.0 + k / HZ for k, got in enumerate(late) if got is not None), None)
    assert first is not None and first >= 2.0 + STILL_S


def ride_px(deg: float, at=(0.0, 0.0)) -> float:
    """How far in the image the point a resting ball at `at` covers moves when the plate rolls by `deg` about its origin."""
    return float(np.hypot(*(seen(at, *plate(deg)) - seen(at, *plate(0.0)))))


@pytest.mark.parametrize("name", sorted(BALLS))
def test_a_ball_that_rolls_while_the_plate_moves_under_it_is_never_taken_for_the_rooms(name):
    """A rolling ball lags the plate: it moves k/(1+k) of the ride a stuck one would. At the longest ride that still leaves it within STILL_PX
    of where it was, nothing may be proven, whatever ball the session was told (#666: golf moves 2.6 px of a 9 px ride)."""
    k = BALLS[name].k
    most = (STILL_PX - 0.05) * (1 + k) / k  # px of a stuck ball's ride
    deg = most / ride_px(1.0)
    angles = [0.0] * HZ + list(np.linspace(0, deg, HZ)) + [deg] * (2 * HZ)
    px0 = seen((0.0, 0.0), *plate(0.0))
    pixels = [px0 + k / (1 + k) * (seen((0.0, 0.0), *plate(a)) - px0) for a in angles]
    assert max(np.hypot(*(p - px0)) for p in pixels) <= STILL_PX
    assert run([plate(a) for a in angles], pixels) == []


class Told:
    """A camera source that keeps the spots it is told; `next`: what its next update() gives."""

    def __init__(self):
        self.told: list = []
        self.next: list = []

    def update(self):
        out, self.next = self.next, []
        return out

    def spot(self, px, d_px):
        self.told.append(tuple(px))


def read_host(pose: np.ndarray, t: float, age: float = 0.0) -> SimpleNamespace:
    """A host at `t` whose encoders read `pose` (mm, deg) `age` s old, while its command has tilted to 12° over the first second."""
    return SimpleNamespace(
        t=t,
        center=np.asarray(RIG["platform"]["center"], float),
        setpoint=np.zeros(6),
        belief=lambda t: plate(12.0 * min(t, 1.0)),
        reads=lambda t, base: (np.asarray(pose, float) - np.asarray(base, float), np.full(6, age)),
    )


def drive(host_of, pixels) -> list:
    """The runner's ticks, one frame of a resting outline each (`host_of(t)`: the host's clock and reads then)."""
    src, host = Told(), StubHost(FrameMode())
    r = runner(host, RealSensor(src, CAM, lambda: 0.0, R_MM))
    for k, px in enumerate(pixels):
        t = k / HZ
        host.__dict__.update(vars(host_of(t)))
        src.next = [Frame(t, t, px, np.full(2, np.nan), d_px=40.0)]
        r.tick(t)
    return src.told


def test_the_ride_is_the_measured_plates_not_the_commands():
    """A drive off or stalled: the command tilts, the plate does not, and the ball that rests on it is no spot of the room (#666)."""
    level = np.r_[HOME, 0.0, 0.0, 0.0]
    px = seen((0.0, 0.0), *plate(0.0))
    assert drive(lambda t: read_host(level, t), [px] * (3 * HZ)) == []
    assert drive(
        lambda t: read_host(np.r_[HOME, 12.0 * min(t, 1.0), 0.0, 0.0], t), [px] * (3 * HZ)
    )  # (the plate did ride: the room's)


def test_reads_too_old_to_say_where_the_plate_is_prove_nothing():
    px = seen((0.0, 0.0), *plate(0.0))

    def moving(age: float):
        return lambda t: read_host(np.r_[HOME, 12.0 * min(t, 1.0), 0.0, 0.0], t, age)

    assert drive(moving(READ_OLD_S), [px] * (3 * HZ))
    assert drive(moving(READ_OLD_S + 0.001), [px] * (3 * HZ)) == []
