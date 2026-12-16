"""A lane of a motion space (space/space.py Space.lane): a thread of its own on the same collider, tables and certificates, its probe's memory
and scratch new. Its verdicts are the Space's (the memory only skips work: tests/test_space_history.py), and two lanes asked at once, on two
threads, answer what each answers alone: the kernels hold no GIL, so one shared scratch would be written by both."""

import threading

import numpy as np
import pytest

from space.collide import Collider
from tests.test_space_history import CHORDS, space_on, walk_to
from space.scene import load_scene


@pytest.fixture(scope="module")
def parent():
    return space_on(Collider(load_scene()))


@pytest.fixture(scope="module")
def alone(parent):
    return [walk_to(parent, c) for c in CHORDS]


def _same(w, f):
    return w["stop"] == f["stop"] and w["u"] == f["u"] and np.array_equal(w["pose"], f["pose"])


def test_a_lane_shares_the_collider_and_nothing_a_query_writes(parent):
    lane = parent.lane()
    assert lane.collider is parent.collider and lane.limits is parent.limits
    a, b = parent.prober, lane.prober
    assert a is not b and a.seen_d is not b.seen_d and a.seen_R is not b.seen_R and a.scratch is not b.scratch
    assert (
        a.drift is not b.drift
        and a.drift.cgraph.seen is not b.drift.cgraph.seen
        and a.tables.stack[0] is not b.tables.stack[0]
    )
    assert a.tables.tab is b.tables.tab and a.drift.T[0] is b.drift.T[0]  # the read-only geometry is the one copy


def test_a_lane_answers_as_the_space_does(parent, alone):
    lane = parent.lane()
    for c, f in zip(CHORDS, alone, strict=True):
        assert _same(walk_to(lane, c), f)


def test_two_lanes_at_once_answer_what_each_answers_alone(parent, alone):
    lanes = [parent.lane() for _ in range(3)]
    got: dict[int, list] = {}
    errors: list[BaseException] = []

    def work(n):
        try:
            got[n] = [walk_to(lanes[n], c) for c in CHORDS for _ in range(2)]
        except BaseException as e:
            errors.append(e)

    threads = [threading.Thread(target=work, args=(n,)) for n in range(3)]
    for t in threads:
        t.start()
    for t in threads:
        t.join(600)
    assert not errors and all(not t.is_alive() for t in threads)
    for n in range(3):
        for k, w in enumerate(got[n]):
            assert _same(w, alone[k // 2])
