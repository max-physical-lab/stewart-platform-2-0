"""The wall's child process (host/wallgate.py): the stream's walks and the slider
ranges answered off the session's thread; a dead child said and replaced
(stale replies: tests/test_stream_chain.py)."""

import json
import time

import numpy as np
import pytest

from host.wallgate import WallGate
from space.scene import ASSETS

HOME = json.loads((ASSETS / "motion_space.json").read_text())["home"]["pose"]


def _until(gate, kind, timeout=120):
    t0 = time.time()
    while time.time() - t0 < timeout:
        for m in gate.poll():
            if m[0] == kind:
                return m
            if m[0] == "error":
                raise AssertionError(m)
        time.sleep(0.02)
    raise AssertionError(f"no {kind} reply in {timeout} s")


@pytest.fixture(scope="module")
def gate():
    g = WallGate(background=True)
    yield g
    g.close()
    assert g.proc is None


def test_a_stream_target_comes_back_certified(gate):
    gate.start(HOME)
    gate.stream([5, -3, 34, 2, -1, 3])
    m = _until(gate, "streamed")
    assert np.allclose(m[2], [5, -3, 34, 2, -1, 3]) and m[3] is None


def test_a_dead_child_is_said_and_a_new_one_starts_with_the_next_stream(gate):
    gate.proc.kill()
    gate.proc.join(timeout=5)
    msgs = gate.poll()
    assert [m[:2] for m in msgs] == [("error", "gate")] and gate.proc is None
    gate.stream([0, 0, 32, 0, 0, 0])  # no start since: dropped, no child spawned for it
    assert gate.proc is None and gate.poll() == []
    gate.start(HOME)
    gate.stream([0, 0, 32, 0, 0, 0])
    assert np.allclose(_until(gate, "streamed")[2], [0, 0, 32, 0, 0, 0])


def test_ranges_hold_the_pose_and_stop_at_the_wall(gate):
    gate.ranges("a", HOME)
    _, key, r = _until(gate, "ranges", timeout=300)
    assert key == "a" and "refused" not in r
    lo, hi = np.array(r["lo"]), np.array(r["hi"])
    assert (lo < np.array(HOME)).all() and (np.array(HOME) < hi).all()
    assert r["why"]["lo"][3] and r["us"] > 0  # roll stops at something named
