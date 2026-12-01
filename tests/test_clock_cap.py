"""The link clock's cap on the emulator's world (host/link/linkio.py Clock): unit tests on an injected monotonic time, so nothing here
depends on the wall clock."""

import os
import random

import pytest

from host.link.linkio import AHEAD, EMU_HANG, Clock


class Mono:
    def __init__(self) -> None:
        self.t = 0.0

    def __call__(self) -> float:
        return self.t


def test_without_a_publish_there_is_no_cap():
    m = Mono()
    c = Clock(mono=m)
    m.t = 5.0
    assert c.now() == pytest.approx(5.0)
    assert c.world_silence() is None and not c.held()


def test_the_cap_holds_link_time_at_the_world_plus_ahead():
    m = Mono()
    c = Clock(mono=m)
    c.publish(0.0)
    m.t = 1.0
    assert c.now() == pytest.approx(AHEAD)
    m.t = 1.01
    assert c.held() and c.wall(1.0) < 0.01  # a waiter looks again within HELD_POLL-ish, not after a second


def test_a_silent_emulator_releases_the_cap_without_a_jump():
    m = Mono()
    c = Clock(mono=m)
    c.publish(0.0)
    m.t = 1.0
    held = c.now()
    m.t = EMU_HANG + 1.0  # silent for more than EMU_HANG since its publish at 0
    assert c.now() == pytest.approx(held)  # the release restarts the segment at the held time
    assert not c.held()
    m.t += 0.5
    assert c.now() == pytest.approx(held + 0.5)


def test_link_time_never_goes_back_across_publishes():
    m = Mono()
    c = Clock(mono=m)
    rng = random.Random(7)
    last = -float("inf")
    world = 0.0
    c.publish(world)
    for _ in range(400):
        m.t += rng.uniform(0.0, 0.05)
        if rng.random() < 0.3:
            world = max(0.0, world + rng.uniform(-0.2, 0.2))  # a world that goes back is still published: the hub never goes back
            c.publish(world)
        now = c.now()
        assert now >= last
        last = now


def test_a_pause_inside_a_hold_does_not_move_link_time():
    m = Mono()
    c = Clock(mono=m)
    c.publish(0.0)
    m.t = 1.0
    c.now()
    c.pause(True)
    m.t = 5.0
    assert c.now() == pytest.approx(AHEAD)
    c.pause(False)
    m.t = 5.2
    assert c.now() == pytest.approx(AHEAD)  # resumed inside the hold: still held, not repaid


def test_only_the_owner_rebases_the_segment(tmp_path):
    m = Mono()
    path = str(tmp_path / "clock")
    owner = Clock(path=path, mono=m)
    other = Clock(path=path, mono=m)
    assert owner.owner and not other.owner
    owner.publish(0.0)
    m.t = 1.0
    seq = other._s[0]
    assert other.now() == pytest.approx(AHEAD)
    assert other._s[0] == seq  # a non-owner never writes the segment
    owner.now()
    assert other._s[0] != seq  # the owner restarts the segment at the held time


def test_a_writer_stopped_mid_record_leaves_the_last_consistent_value_standing():
    m = Mono()
    c = Clock(mono=m)
    c.publish(0.0)
    assert c.world_wall() == 0.0  # a consistent read: kept as the fallback
    c._s[4] = 3.0  # an odd seqlock count: a writer stopped between its two increments
    assert c.world_wall() == 0.0  # the last consistent publish stands: the reader does not die of it
    m.t = 1.0
    assert c.now() == pytest.approx(AHEAD)
    m.t = 1.0
    fresh = Clock(mono=m)  # made at 1: its line is 0 there
    fresh._s[4] = 1.0  # torn before any consistent value: no world yet, no cap
    m.t = 2.0
    assert fresh.world_wall() is None and fresh.now() == pytest.approx(1.0)


def test_a_wrong_size_file_is_recreated_by_its_owner(tmp_path):
    path = str(tmp_path / "clock")
    with open(path, "wb") as f:
        f.write(b"garbage")
    c = Clock(path=path, mono=Mono())
    assert c.owner and os.path.getsize(path) == 64


def test_world_silence_counts_wall_seconds_since_the_publish():
    m = Mono()
    c = Clock(mono=m)
    assert c.world_silence() is None
    c.publish(0.0)
    m.t = 2.5
    assert c.world_silence() == pytest.approx(2.5)
