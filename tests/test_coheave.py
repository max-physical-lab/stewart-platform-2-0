"""catching/coheave.py: the heave's depth against the tilt the first contact asks."""

from types import SimpleNamespace
from typing import Any

import numpy as np

from catching.coheave import TOL, Depth, floor, hold_cap, room
from catching.tiltcap import cap_any


class _Z:
    """A heave: z0 mm falling at v mm/s from t0 (only .at(t) is read)."""

    def __init__(self, z0, v=0.0, t0=0.0):
        self.z0, self.v, self.t0 = z0, v, t0

    def at(self, t, d=0):
        return self.z0 + self.v * max(t - self.t0, 0.0) if d == 0 else self.v


def _cap_of_z(P: np.ndarray) -> np.ndarray:
    """A cap that rises 0.5°/mm of plate height from 0 at z = 0 to 8° (the shield's shape below its plateau)."""
    return np.clip(0.5 * P[:, 2], 0.0, 8.0)


def test_floor_is_the_lowest_height_that_allows_the_aim():
    for need in (2.0, 4.0, 6.0):
        fl = floor(_cap_of_z, (0.0, 0.0), need, 40.0)
        assert fl is not None and abs(fl - (2.0 * (need - TOL))) < 1.25 + 1e-9  # (on the 1.25 mm steps)
        assert _cap_of_z(np.array([[0, 0, fl, 0, 0, 0.0]]))[0] >= need - TOL
    assert floor(_cap_of_z, (0.0, 0.0), 8.0, 10.0) is None  # no height up to 10 mm gives 8°
    assert floor(_cap_of_z, (0.0, 0.0), 12.0, 40.0) is not None  # (an aim past the table's 8° asks 8°)


def test_hold_cap_reads_the_plate_as_it_descends_through_the_hold():
    still = _Z(10.0)
    assert hold_cap(_cap_of_z, (0.0, 0.0), still, 0.5) == 5.0
    down = _Z(10.0, -500.0, 0.3)  # at −500 mm/s from 0.3 s on: 5 mm over the 10 ms hold
    assert hold_cap(_cap_of_z, (0.0, 0.0), down, 0.3) < hold_cap(_cap_of_z, (0.0, 0.0), still, 0.3)
    assert room(_cap_of_z, (0.0, 0.0), still, 0.5, 4.0) == 1.0  # 5° of cap against a 4° aim
    assert room(_cap_of_z, (0.0, 0.0), still, 0.5, 20.0) == 5.0 - 8.0  # (an aim past the table's 8° asks 8°)


def test_a_throw_replans_shallower_where_the_tilt_is_short_and_stays_within_the_limits():
    """vh 500 ψ 90 golf from 100 mm: the first touch's cushion leaves the plate where the shield's cap is under the aim; with `depth` the heave is
    planned again in a shallower band (counted), the trial raises nothing and breaks no drive limit."""
    from catching.frontier import trial

    c = {"ball": "golf", "h": 100.0, "r": 0.0, "phi": 0.0, "i": 1, "seed": 11, "de": 0.0, "mu": 1.0, "cd": 1.0, "latency": 0.02, "noise_px": 0.5,
         "level": [0.02, -0.01], "vh": 500.0, "psi": 90.0, "spec": {}}
    m = trial(("default", c))
    assert "error" not in m, m.get("error")
    assert m["counts"]["heave_depth_tried"] > 0 and m["counts"]["heave_depth_taken"] <= m["counts"]["heave_depth_tried"]
    assert not m["violated"]
    assert trial(("default", {**c, "spec": {"depth": 0.0}}))["counts"]["heave_depth_tried"] == 0  # (off: the plan is the one it was)


def test_depth_is_on_by_default():
    from host.catchspec import CatchSpec

    assert CatchSpec().depth  # (paired n 1792: +7.2 [+5.8, +8.7], docs/catching-frontier.md §4)


class _Plans(Depth):
    """Depth's bookkeeping on a stub planner: `_banded` plans a heave standing at the band's floor (`gain`: else always at `start`, a cut band that
    does not help) and counts what `_snap` must put back: plans, and jumps told apart by band (1 in the full band, 5 in a cut one)."""

    def __init__(self, gain: bool = True, start: float = 0.0):
        self.spec = SimpleNamespace(pull_need=4.0, pull_max=0.0)
        self.goal, self.home_xy, self.ball, self.r = np.zeros(2), np.zeros(2), SimpleNamespace(restitution=0.7), 21.0
        self.pending, self.phase, self.done = None, None, 0
        self.stats = {"plans": 0, "failed": 0, "jumps": 0, "heave_depth_tried": 0, "heave_depth_taken": 0}
        self.gain, self.start, self.bands = gain, start, []

    def _pull_cap(self):
        return _cap_of_z

    def _depth_cap(self):
        return _cap_of_z

    def _count(self, k):
        self.stats[k] += 1

    def _banded(self, now, zb):
        cut = zb[0] > 0.0
        self.bands.append(zb)
        self.stats["plans"] += 1
        self.stats["jumps"] += 5 if cut else 1
        z = zb[0] if cut and self.gain else self.start
        self.pending = (0.5, _Z(z), [{"t": 1.0, "kind": "touch"}])
        self.phase, self.done = f"band{zb}", self.done + 1


def _deepen(c: _Plans, band=(-10.0, 40.0)):
    """The first plan made as `_replan` does (`pre` the state before it), then `_deepen`: -> the first plan's (pending, phase, done, counters)."""
    before, pre = c.pending, c._snap()
    c._banded(0.0, band)
    first = (c.pending, c.phase, c.done, dict(c.stats))
    c._deepen(0.0, band, before, pre, {}, None, None, 100.0, 100.0)
    return first


def test_a_rejected_alternative_leaves_the_first_plan_as_it_was():
    """The alternative (band cut at the floor) is no better: pending, phase, done and the counters are the first plan's, the attempt is counted."""
    c = _Plans(gain=False)
    first = _deepen(c)
    assert len(c.bands) == 2 and c.bands[1][0] > 0.0  # (planned again inside the band cut at the floor)
    assert c.pending is first[0] and c.phase == first[1] and c.done == first[2]
    assert c.stats == {**first[3], "heave_depth_tried": 1}
    assert c.stats["plans"] == 1 and c.stats["jumps"] == 1  # (the alternative's 5 jumps are gone)


def test_an_alternative_with_more_room_replaces_the_first_plan():
    """Taken: the plan is the alternative's, made on the state before the first (plans +1 once, not twice), with room up by more than TOL."""
    c = _Plans(start=2.0)  # (the first plan stands at 2 mm: cap 1°, 3° short of the 4° aim)
    before_room = room(_cap_of_z, np.zeros(2), _Z(2.0), 1.0, 4.0)
    first = _deepen(c)
    assert c.stats["heave_depth_tried"] == c.stats["heave_depth_taken"] == 1
    assert c.pending is not first[0] and c.phase != first[1]
    assert c.stats["plans"] == 1 and c.stats["jumps"] == 5 and c.done == 1  # (the alternative's, not the first's, nor both)
    assert room(_cap_of_z, np.zeros(2), c.pending[1], 1.0, 4.0) > before_room + TOL


def test_a_plan_with_room_is_not_planned_again():
    c = _Plans(start=20.0)  # (cap 8°)
    first = _deepen(c)
    assert len(c.bands) == 1 and c.pending is first[0] and c.stats["heave_depth_tried"] == 0


def test_the_depth_reads_the_shield_not_g():
    """`pull_shield` off (or a mode with no shield) must not hand the depth g (`tiltcap.envelope`, up to 4.5° above the shield's cap)."""
    from catching.filtered import FilteredCatch

    assert Depth._depth_cap(_Plans.__new__(_Plans)) is cap_any  # (the table's certified cap toward any push)
    shield = SimpleNamespace(cap_any=lambda p: np.full(len(p), 3.0))
    f: Any = SimpleNamespace(shield=shield, spec=SimpleNamespace(pull_shield=False))
    f._shield = lambda: FilteredCatch._shield(f)
    assert FilteredCatch._pull_cap(f) is None  # (the pull-in reads g)
    assert FilteredCatch._depth_cap(f) is shield.cap_any  # (the depth, the shield's)
