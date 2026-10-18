"""The wall's child process (host/gate.py): the stream's walks and the slider
ranges answered off the session's thread, stale stream replies dropped."""

import json
import time

import numpy as np
import pytest

from host.gate import Gate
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
    g = Gate(background=True)
    yield g
    g.close()
    assert g.proc is None


def test_a_stream_target_comes_back_certified(gate):
    gate.start(HOME)
    gate.stream([5, -3, 34, 2, -1, 3])
    m = _until(gate, "streamed")
    assert np.allclose(m[2], [5, -3, 34, 2, -1, 3]) and m[3] is None


def test_a_reply_of_an_earlier_stream_is_dropped(gate):
    gate.start(HOME)
    gate.stream([0, 0, 30, -40, 0, 0])  # far: walked to the wall
    gate.start(HOME)  # a new stream before it comes back
    gate.stream([0, 0, 32, 0, 0, 0])
    m = _until(gate, "streamed")
    assert np.allclose(m[2], [0, 0, 32, 0, 0, 0]), m  # the old walk's reply never shows


def test_ranges_hold_the_pose_and_stop_at_the_wall(gate):
    gate.ranges("a", HOME)
    _, key, r = _until(gate, "ranges", timeout=300)
    assert key == "a" and "refused" not in r
    lo, hi = np.array(r["lo"]), np.array(r["hi"])
    assert (lo < np.array(HOME)).all() and (np.array(HOME) < hi).all()
    assert r["why"]["lo"][3] and r["us"] > 0  # roll stops at something named
