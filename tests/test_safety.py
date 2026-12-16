"""The host's geometric safety (host/safety/guard.py) over the motion space."""

import numpy as np
import pytest

from host.safety.guard import Safety
from host.safety.wayout import SEPARATE, Exit, closing, deficits
from space.collide import on_meshes
from space.runtime import Report


@pytest.fixture(scope="module")
def safety():
    return Safety()


def test_a_reachable_stream_target_passes_unchanged(safety):
    safety.start(np.zeros(6))
    target = np.array([5.0, -3, 4, 2, -1, 3])
    assert np.allclose(safety.stream(target), target) and safety.limit is None


def test_an_unreachable_stream_target_stops_at_the_crank_stop_and_says_so(safety):
    safety.start(np.zeros(6))
    got = safety.stream([0, 0, 0, 30, 0, 0])
    assert 10 < got[3] < 30 and np.allclose(got[[0, 1, 2, 4, 5]], 0, atol=1e-6)  # along the line, short of it
    assert "R1 limit" in safety.limit
    back = safety.stream([0, 0, 0, 5, 0, 0])  # back inside: from where it stopped
    assert np.allclose(back, [0, 0, 0, 5, 0, 0]) and safety.limit is None


def test_a_move_out_of_the_space_is_refused_with_how_far_it_gets(safety):
    safety.move(np.zeros(6), [0, 0, 8, 0, 4, 0])
    with pytest.raises(ValueError, match=r"leaves the motion space at \d+ % \(L\d R1 limit"):
        safety.move(np.zeros(6), [0, 0, 0, 30, 0, 0])


def test_a_plant_built_for_another_space_is_refused(safety):
    with pytest.raises(RuntimeError, match="npm run space"):
        Safety(signature="00000000", srv=safety.srv)


def test_close_leaves_the_engine_serving(safety):
    Safety(srv=safety.srv).close()  # its mover and wall only
    assert safety.mover.segment([0, 0, 0, 1, 0, 0], meshes=False).pose is not None


def test_a_refused_move_leaves_the_stream_where_it_was(safety):
    safety.start(np.zeros(6))
    safety.stream([0, 0, 0, 30, 0, 0])  # stopped short at the crank stop, and why
    cursor, limit = safety.cursor.copy(), safety.limit
    with pytest.raises(ValueError, match="leaves the motion space"):
        safety.move(np.zeros(6), [0, 0, 0, 30, 0, 0])
    assert np.allclose(safety.cursor, cursor) and safety.limit == limit
    assert np.allclose(safety.stream([0, 0, 0, 5, 0, 0]), [0, 0, 0, 5, 0, 0])  # walked from that cursor


COLD = [
    0,
    0,
    -30.25,
    0,
    0,
    0,
]  # a cold machine on its R1 stops (R1 −25.7° at z −30.25; the space ends at −28.48, by the error)


def test_closing_is_a_new_deficit_or_a_grown_one():
    rep: Report = {
        "pairs": [{"a": "x", "b": "y", "d": 0.2}, {"a": "x", "b": "z", "d": 2.0}],
        "joints": [{"leg": 1, "joint": "R1", "past": 0.004}],
    }
    before = deficits(rep, 1.5)
    assert before == {
        ("pair", "x", "y"): pytest.approx(on_meshes(1.5) - 0.2),
        ("joint", 1, "R1"): 0.004,
    }  # 2 mm is clear
    assert closing(before, {("pair", "x", "y"): 1.0}) is None  # opening up, the joint off its stop
    grown, new = closing(before, {("pair", "x", "y"): on_meshes(1.5) - 0.1}), closing(before, {("pair", "x", "z"): 0.1})
    assert grown is not None and "closes in" in grown
    assert new is not None and "closes in" in new  # a new one
    assert closing(before, {("pair", "x", "w"): 0.005}) is None  # at the margin's edge: the meshes' noise


def _rep(d=None, past=None) -> Report:
    return {
        "pairs": [] if d is None else [{"a": "legs/leg_0/p", "b": "legs/leg_1/q", "d": d}],
        "joints": [] if past is None else [{"leg": 1, "joint": "R1", "past": past}],
    }


def test_the_way_out_ratchets_and_lets_go_of_what_it_rests_on():
    creep = Exit(1.5)  # small steps do not add up: each against its best
    assert not any(creep.feed(_rep(d)) for d in [1.0, 0.995, 0.991])
    assert "closes in" in (creep.feed(_rep(0.989)) or "")  # 0.002 on the last, 0.011 on its best
    edge = Exit(1.5)  # a new deficit within CLOSING (the margin's edge), once: then it may not grow
    rim = on_meshes(1.5)  # the margin on the meshes (the reports' d)
    assert edge.feed(_rep(past=0.004)) is None and edge.feed(_rep(rim - 0.005, 0.003)) is None
    assert "closes in" in (edge.feed(_rep(rim - 0.006, 0.003)) or "")
    off = Exit(1.5)  # resting on a pair: off within SEPARATE samples, and stays off
    assert off.feed(_rep(-0.05)) is None and off.feed(_rep(0.005)) is None and off.feed(_rep(0.2)) is None
    assert "touching" in (off.feed(_rep(0.0)) or "")
    slide = Exit(1.5)  # in contact no deeper than it has been, for SEPARATE samples (sliding off what it rests on)
    assert not any(slide.feed(_rep(d)) for d in [-0.05, -0.052, 0.3])
    deeper = Exit(1.5)  # pressed into what it rests on: refused at once (its depth, report's d < 0, is ratcheted)
    assert deeper.feed(_rep(-0.05)) is None
    assert "reads deeper (0.065 mm in, at most 0.060" in (deeper.feed(_rep(-0.065)) or "")
    stuck = Exit(1.5)  # the depth is a lower bound, monotone only while shallow: SEPARATE still bounds a contact
    assert not any(stuck.feed(_rep(-0.05)) for _ in range(SEPARATE))
    assert "does not come off" in (stuck.feed(_rep(-0.05)) or "")
    falls = Exit(1.5)  # pressed through a thin part: the reading falls, then 0 (no vertex inside), never off
    assert falls.feed(_rep(-0.3)) is None and falls.feed(_rep(-0.1)) is None
    assert "does not come off" in (falls.feed(_rep(0.0)) or "")
    near = Exit(1.5)  # resting within HOLD, not quite touching: it too must come off
    assert not any(near.feed(_rep(0.005)) for _ in range(SEPARATE))
    assert "does not come off" in (near.feed(_rep(0.005)) or "")
    new = Exit(1.5)
    new.feed(_rep(past=0.004))
    assert "L0 p × L1 q touching" in (new.feed(_rep(0.0, 0.003)) or "")
    clear = Exit(1.5)
    assert not clear.clear  # nothing fed yet
    clear.feed(_rep(past=0.004))
    assert clear.feed(_rep()) is None and clear.clear


def test_from_its_stops_a_move_must_leave_them(safety):
    assert len(safety.move(COLD, [0, 0, 30, 0, 0, 0])) == 2  # up and away: the straight line
    # the line to a yawed target drives legs 1, 3, 5 back onto R1 (touching at 1 %), and so does the way down
    # toward it once off (after 4 samples): out toward home instead, then in the space to the target
    points = safety.move(COLD, [0, 0, -19, 0, 0, 25])
    assert len(points) > 2 and np.allclose(points[-1], [0, 0, -19, 0, 0, 25])
    with pytest.raises(ValueError, match="outside the motion space"):
        safety.start(COLD)  # no stream from outside


def test_a_shallow_rest_comes_off_measured_a_deep_or_stalling_one_does_not():
    # the simulated machine sinks into what it rests on (felix's deploy: 0.177 mm into L1's crank yoke, R1 0.49°
    # past): off at ~0.034 mm a sample, past SEPARATE; let on while it measurably comes off, shallow, LEAVE at most
    sink = Exit(1.5)
    assert not any(sink.feed(_rep(d)) for d in [-0.177, -0.143, -0.109, -0.074, -0.04, -0.006, 0.03, 0.4])
    stall = Exit(1.5)  # stops coming off: refused
    assert not any(stall.feed(_rep(d)) for d in [-0.177, -0.143, -0.109])
    assert "does not come off" in (stall.feed(_rep(-0.105)) or "")
    deep = Exit(1.5)  # deeper than SHALLOW once: SEPARATE as before, however it reads after
    assert not any(deep.feed(_rep(d)) for d in [-0.3, -0.2])
    assert "does not come off" in (deep.feed(_rep(-0.1)) or "")


def test_a_rest_on_a_joints_own_stop_leaves_as_the_joint_comes_back():
    # REAL 2026-12-12 (#579): parked 2° past L4 R1, its crank yoke 0.9 mm into the rod's end plate, deeper than SHALLOW
    a, b = "legs/leg_4/crank_yoke/clamp_b", "legs/leg_4/rod/end_plate_a"

    def rest(d, past, leg=4) -> Report:
        stop = f"legs/leg_{leg}/crank_yoke/clamp_a"  # the table names one part of each of the two bodies
        return {
            "pairs": [{"a": a, "b": b, "d": d}],
            "joints": [{"leg": leg, "joint": "R1", "past": past, "a": stop, "b": b}] if past else [],
        }

    out = Exit(1.5)  # deep, and coming off slowly in depth: the joint says it is leaving; then the depth, shallow
    assert not any(
        out.feed(rest(*s)) for s in [(-0.9, 2.0), (-0.9, 1.6), (-0.9, 1.2), (-0.6, 0.6), (-0.2, 0), (0.3, 0)]
    )
    still = Exit(1.5)  # the joint does not come back: refused, as any deep rest
    assert not any(still.feed(rest(-0.9, 2.0)) for _ in range(SEPARATE))
    assert "does not come off" in (still.feed(rest(-0.89, 2.0)) or "")
    back = Exit(1.5)  # the joint back in its range and the contact still deep: refused
    assert not any(back.feed(rest(*s)) for s in [(-0.9, 2.0), (-0.9, 1.0)])
    assert "does not come off" in (back.feed(rest(-0.5, 0)) or "")
    late = Exit(
        1.5
    )  # the joint is back and the contact shallow: the depth is judged from there, not by the deepest it was past the range
    assert not any(
        late.feed(rest(*s)) for s in [(-0.9, 2.0), (-0.9, 1.0), (-0.2, 0), (-0.15, 0), (-0.1, 0), (-0.05, 0), (0.3, 0)]
    )
    other = Exit(1.5)  # another leg's joint vouches for nothing here
    assert not any(other.feed(rest(-0.9, p, leg=3)) for p in [2.0, 1.6])
    assert "does not come off" in (other.feed(rest(-0.9, 1.2, leg=3)) or "")


def test_a_route_reports_its_pieces_and_stops_when_cancelled(safety):
    from host.safety.escape import PIECES, route

    heard = []
    home, there = [0, 0, 30, 0, 0, 0], [5, 0, 30, 0, 0, 5]
    assert np.allclose(route(safety.mover, home, there, lambda s, f: heard.append(f))[-1], there)
    assert heard == [k / PIECES for k in range(PIECES)]  # the straight line, a quarter at a time
    with pytest.raises(ValueError, match="cancelled"):
        route(safety.mover, home, there, cancelled=lambda: True)


STUCK = [
    -15.218,
    4.121,
    65.568,
    8.394,
    29.009,
    -43.742,
]  # 2026-12-01 REAL: released at z 135 mm, it came to rest here (σ_min 0.306)


def test_by_the_cranks_a_rest_near_singular_goes_home_on_the_crank_line(safety):
    """The way out by the cranks (host/safety/crankway.py): from the 12-01 rest the cranks turned together toward
    home's angles keep every nominal clearance; with no in-space route allowed it follows the line to home, every
    sample through the way out's rule (a pair closing in, a touch or a sample out of reach refuses)."""
    from host.safety.crankway import by_cranks
    from core.rig import rig_of
    from kin.crank import CrankIK

    def no_route(c):
        raise ValueError("no route")

    home = safety.refuge
    pts = by_cranks(
        safety.mover, CrankIK(rig_of()), STUCK, home, safety.mover.margin, lambda: False, lambda s, f: None, no_route
    )
    assert np.allclose(pts[0], STUCK) and np.allclose(pts[-1], home) and len(pts) > 10
    steps = np.abs(np.diff(np.asarray(pts), axis=0)).max(0)
    assert steps[:3].max() < 1.0 and steps[3:].max() < 1.0  # points a chunk apart (CHUNK × WAY_STEP), not one leap
    with pytest.raises(ValueError, match="cancelled"):
        by_cranks(
            safety.mover, CrankIK(rig_of()), STUCK, home, safety.mover.margin, lambda: True, lambda s, f: None, no_route
        )


def test_an_ill_conditioned_rest_untwists_in_place_first(safety):
    """From the 12-01 rest (σ_min 0.306 under the space's 0.33) the way out heads first for the rest untwisted in place
    (angles to zero at its own x, y, z), and the move it certifies ends home."""
    aims = safety._aims(STUCK, safety.refuge)
    assert np.allclose(aims[0], [*STUCK[:3], 0, 0, 0])
    pts = safety.move(STUCK, safety.refuge)
    assert np.allclose(pts[0], STUCK) and np.allclose(pts[-1], safety.refuge)
