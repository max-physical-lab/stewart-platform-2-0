"""vision/still.py (#630, #638): only an outline that stayed while a ball there would have ridden the plate is the room's. The camera is the
rig's own; the plate turns about its origin, or about the balancer's pivot (control/balancer.py: just above the ball), where a ball barely moves."""

import numpy as np
import pytest

from core.rig import rig_of
from host.served.realsensor import RealSensor
from hw.ball import BALLS
from hw.camera import Camera, Frame
from kin.crank import pose_rotation
from tests.built import home
from vision.still import STILL_S, Still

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
    """Level, a second's ramp to 10°, held."""
    return [0.0] * HZ + list(np.linspace(0, 10, HZ)) + [10.0] * int(hold_s * HZ)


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
        s.look([Frame(k / HZ, k / HZ, px, np.full(2, np.nan), d_px=40.0)], lambda t, pose=pose: pose)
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
    wobble = [px0 + np.array([2.0 * (k % 2), 0.0]) for k in range(len(angles))]  # 0 or 2 px from the first: within STILL_PX of it
    assert run([plate(a) for a in angles], wobble)
    walking = [px0 + np.array([5.0 * (k // 3 % 2), 0.0]) for k in range(len(angles))]  # 5 px steps every 3 frames: never 1 s in one place
    assert run([plate(a) for a in angles], walking) == []


def test_an_outline_is_the_rooms_at_exactly_still_s_and_not_a_moment_before():
    """The edge of the second's wait (`t - t0 < STILL_S`): the ride is already past its bound (2.3° is 9.2 px), only the time decides."""
    px = seen((0.0, 0.0), *plate(0.0))

    def at(t: float):
        still = Still(CAM, R_MM)
        still.look(0.0, px, *plate(0.0))
        return still.look(t, px, *plate(2.3))

    assert at(STILL_S - 1e-3) is None
    assert at(STILL_S) is not None
