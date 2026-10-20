"""host/catch.py's glide hooks (catching/intercept.py extends them) leave base Catch as it was: its base never leaves
home's x, y, so the cap read off the pose (z below home or as far sideways) is the cap read off z alone."""

from types import MethodType, SimpleNamespace
from typing import Any

import numpy as np

from catching.traj import Path
from host.catch import GLIDE_NEAR, GLIDE_RAMP, Catch, CatchSpec


def _catch(home: np.ndarray) -> Any:  # a stub with what the hooks read (no plant, no host)
    c: Any = SimpleNamespace(base=home, spec=CatchSpec(z_wait=25.0),
                        balance=SimpleNamespace(policy=SimpleNamespace(spec=SimpleNamespace(tilt_max=8.0))))
    c._pose = MethodType(Catch._pose, c)
    return c


def _cap_by_z(c, z: float) -> float:  # the cap before the hooks (host/catch.py at 46620f5)
    f = np.clip(1 - (c.base[2] - z - GLIDE_NEAR) / GLIDE_RAMP, 0.0, 1.0)
    return float(c.spec.glide_tilt + f * (8.0 - c.spec.glide_tilt))


def test_the_cap_of_a_base_at_home_xy_is_the_cap_by_z():
    home = np.array([0.0, 0.0, 30.0, 0.0, 0.0, 0.0])
    c = _catch(home)
    for z in np.linspace(-20.0, 60.0, 161):
        base = home.copy()
        base[2] = z
        assert Catch._glide_cap(c, base) == _cap_by_z(c, float(z)), z


def test_the_glided_base_is_the_glide_at_z():
    home = np.array([1.0, -2.0, 30.0, 0.0, 0.0, 0.0])
    c = _catch(home)
    c.glide = Path(-10.0, 0.0).to(0.4, (30.0, 0, 0))
    for t in np.linspace(0.0, 0.5, 51):
        np.testing.assert_array_equal(Catch._glided(c, t), c._pose(c.glide.at(t)))
