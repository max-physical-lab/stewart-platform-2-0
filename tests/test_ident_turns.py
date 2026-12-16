"""ident/turns.py: a boot with the turn counts unknown (a wrong turn is 11–17 mm / 4.5–5.7° of plate pose a leg) gets
them back from the markers' pixels, with the encoders' zero error and the camera's pixel noise on (docs/bringup.md §1)."""

import numpy as np
import pytest

from hw.camera import Camera
from kin.crank import CrankIK
from host.sense import marker
from ident import turns
from host.cal.calibrate import BASES, HOME, TESTS
from host.cal.homing import Homing

RATIO = 16.0
POSES = [np.zeros(6), HOME, *TESTS, HOME + [0, 0, -30, 12, -10, 15], *BASES]


@pytest.mark.parametrize("seed", range(4))
def test_turn_counts_come_back_from_the_markers(seed, rig_json):
    ik, cam, rng = CrankIK(rig_json), Camera(rig_json), np.random.default_rng(seed)
    h, turn, worst = Homing(ik), 2 * np.pi / RATIO, 0.0
    for sp in POSES:
        z = rng.normal(0, 0.02, 6)  # the encoders' zero error: the crank is where the host's coordinate + z says
        q = ik.solve(sp, h.q0)  # the host's crank coordinates: turn k and residue
        k_true = np.floor(q / turn).astype(int)
        px = marker.pixels(
            h.stands(sp, z), cam
        )  # the board's corners; the unprinted ones and those off the image are not seen (NaN)
        seen = np.array([cam.in_image(p) for p in px]) & marker.USABLE
        assert seen.sum() >= 6, (
            sp,
            seen.sum(),
        )  # a pose needs six coordinates: the board is in view at every pose, the landing one included
        obs = np.where(seen[:, None], px + rng.normal(0, 0.3, px.shape), np.nan)
        k, margin = turns.from_markers(ik, RATIO, q - k_true * turn, obs, cam, None, sp)
        assert (k == k_true).all(), (sp, k, k_true)
        worst = max(worst, margin.max())
    assert worst < turns.AMBIGUOUS, (
        worst
    )  # of a turn: set by the zero error (z sd 0.02 rad = 0.05 turn; 3 draws reach 0.16), not the camera
