"""#858: the two maps from a lean to a pose are not one function (kin/tilt.py `tilt_pose`: θ, push -> pose, the certified cone's; control/ctlkernel.py
`tilt_pose`: the ball's acceleration -> pose, compiled, the balancer's and the crank bound's), but they must say the same pose for the same lean. They
differ in the last digit by design (`toward` rounds with math.degrees, the kernel with / DEG: motion_space's certified caps depend on the first), so the
two are held equal to a tolerance far below any physical meaning, not bit for bit."""

import math

import numpy as np

from control.ctlkernel import tilt_pose as kernel_pose
from core.units import G_MM
from kin import tilt as cone

TOL = (
    1e-9  # mm and deg: rounding only (the maps differ by an ulp or two); a changed convention or sign is orders larger
)
PIVOT = np.array([0.0, 0.0, 120.0])  # mm: any point on the plate's axis


def _kernel(theta: float, push: float, k: float = 0.4) -> np.ndarray:
    """The kernel's pose for the lean (θ, push): the acceleration whose plate-frame tilt it is (a = G n / (1 + k))."""
    n = math.sin(math.radians(theta))
    ax, ay = G_MM * n * math.cos(math.radians(push)) / (1 + k), G_MM * n * math.sin(math.radians(push)) / (1 + k)
    pose = np.zeros(6)
    kernel_pose(ax, ay, k, 45.0, PIVOT, pose)  # (a cap far above the lean: it never cuts)
    return pose


def test_the_balancers_map_and_the_cones_map_say_the_same_pose_for_the_same_lean():
    rng = np.random.default_rng(858)
    worst = 0.0
    for theta, push in zip(rng.uniform(0.0, 15.0, 200), rng.uniform(-180.0, 180.0, 200), strict=True):
        got, want = _kernel(theta, push), cone.tilt_pose(np.zeros(6), PIVOT, theta, push)
        worst = max(worst, float(np.abs(got - want).max()))
    assert worst < TOL, f"the two tilt maps differ by {worst:.3g} (mm, deg): a convention changed in one of them"


def test_a_lean_past_the_kernels_cap_is_cut_to_the_cap():
    pose = np.zeros(6)
    kernel_pose(1e5, 0.0, 0.4, 12.0, PIVOT, pose)  # (an acceleration far past the cap)
    assert abs(cone.lean(pose) - 12.0) < 1e-6, "the kernel's pose is cut to its cap (the cone, deg)"
