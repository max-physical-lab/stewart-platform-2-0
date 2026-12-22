"""host/served/realmove.py Go: the plan's clock starts at the first tick that runs it, not when the Go is made (12-01: a 0.1 s approach move
handed over ~20 ms late began 8 % along its path, a 0.16 deg step, and the runtime acceleration guard stopped the host)."""

from __future__ import annotations

import numpy as np

from host.served.realmove import Go


class Ramp:
    """A plan: 0 -> 1 over T s."""

    T = 0.1
    end = np.ones(6)

    def __call__(self, s: float) -> np.ndarray:
        return np.full(6, s / self.T)


def test_the_first_tick_is_the_plans_start_however_late_it_comes():
    g = Go(Ramp())
    assert g.state(5.0)["progress"] == 0.0 and not g.over(5.0)
    assert np.allclose(g.pose(5.0, None), 0.0)  # (made long before: still its start)
    assert np.allclose(g.pose(5.05, None), 0.5)
    assert g.over(5.11) and g.state(5.2)["progress"] == 1.0


def test_a_frame_says_where_the_move_ends_from_its_first_tick():
    assert Go(Ramp()).state(0.0)["to"] == [1.0] * 6
