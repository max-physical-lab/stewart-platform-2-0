"""The link clock's cap on the emulator's world (hwc/motor/clock.py Clock): unit tests on an injected monotonic time, so nothing here
depends on the wall clock."""

import fcntl
import itertools
import os
import random
import threading
import time

import pytest

from hwc.motor.fwcfg import const
from hwc.motor.clock import AHEAD, EMU_HANG, HELD_POLL, HOLD_MAX, PAUSED_POLL, Clock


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


def test_a_held_world_never_ages_a_read_past_half_the_firmwares_limit():
    """#653: what the host takes from a held world is as much older as the link time runs ahead of it, and the host behind the G474's read limit
    stops a move short (a lead of the limit itself did that to every move)."""
    m = Mono()
    c = Clock(mono=m)
    c.publish(0.0)
    m.t = 1.0
    assert c.now() - 0.0 < const("READ_FRESH") / 2


TICK = 0.005  # wall s between the hub's reads while its runner runs (hwc/serve/machine/runner.py SYNC_HZ 200)


def test_a_silent_emulator_read_through_releases_the_cap_without_a_jump():
    """The hub's runner reads link time every tick: each read rebases the segment at the held time, so the release (the segment's line) is
    no further on than one read's gap."""
    m = Mono()
    c = Clock(mono=m)
    c.publish(0.0)
    m.t = 1.0
    held = c.now()
    for k in range(1, int((EMU_HANG - 1.0) / TICK)):  # silent; read every tick up to EMU_HANG since its publish at 0
        m.t = 1.0 + k * TICK
        assert c.now() == pytest.approx(held)
    last = m.t
    m.t = EMU_HANG + TICK  # past EMU_HANG
    assert c.now() == pytest.approx(held + (m.t - last))  # the line from the last read: one gap on, not the silence
    assert m.t - last <= 2 * TICK + 1e-9 and not c.held()
    m.t += 0.5
    assert c.now() == pytest.approx(held + (m.t - last))


def test_a_release_reads_the_same_in_the_hub_and_in_another_reader_of_its_file(tmp_path):
    """#1841: the daemon reads the hub's clock file as any other reader does, and a released cap is the segment's line
    (rtcore/testdata/link_clock_golden.json). While the hub does not read (an open: its runner has not started), the world falls silent past
    EMU_HANG and another reader reads the release. The hub then reads the same time, never one behind it: a reader's time never goes back,
    and the daemon's tick, paced on its own, would answer nothing until the hub caught up."""
    m = Mono()
    path = str(tmp_path / "clock")
    hub = Clock(path=path, mono=m)
    emulator, daemon = Clock(path=path, mono=m), Clock(path=path, mono=m)
    emulator.publish(0.0)
    m.t = 1.0
    held = hub.now()
    assert hub.held() and daemon.now() == pytest.approx(held)
    m.t = EMU_HANG + 1.0  # silent past EMU_HANG since its publish at 0; neither read in between
    seen = daemon.now()
    assert seen == pytest.approx(held + EMU_HANG)  # released: the segment's line, from the hub's last read
    assert hub.now() == pytest.approx(seen)
    m.t += 0.5
    in_hub, in_daemon = hub.now(), daemon.now()
    assert in_hub == pytest.approx(in_daemon) and in_hub == pytest.approx(seen + 0.5)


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
            world = max(
                0.0, world + rng.uniform(-0.2, 0.2)
            )  # a world that goes back is still published: the hub never goes back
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
    version = other.segment_version
    assert other.now() == pytest.approx(AHEAD)
    assert other.segment_version == version  # a non-owner never writes the segment
    owner.now()
    assert other.segment_version != version  # the owner rebases the segment at the held time


def test_a_writer_stopped_mid_record_leaves_the_last_consistent_value_standing(tmp_path):
    m = Mono()
    path = str(tmp_path / "clock")
    c = Clock(path=path, mono=m)
    c.publish(0.0)
    assert c.world_wall() == 0.0
    holder = os.open(
        path, os.O_RDWR
    )  # a writer stopped inside its record: it holds the file's lock (another open file description)
    fcntl.flock(holder, fcntl.LOCK_EX)
    try:
        assert c.world_wall() == 0.0  # the last value this reader read stands: it does not wait on the stopped writer
        m.t = 1.0
        assert c.now() == pytest.approx(AHEAD)
    finally:
        fcntl.flock(holder, fcntl.LOCK_UN)
        os.close(holder)


def test_a_record_never_read_while_its_writer_is_stopped_raises_rather_than_reading_zeros(tmp_path):
    m = Mono()
    path = str(tmp_path / "clock")
    Clock(path=path, mono=m).publish(0.0)
    holder = os.open(path, os.O_RDWR)
    fcntl.flock(holder, fcntl.LOCK_EX)
    try:
        with pytest.raises(OSError, match="never read"):
            Clock(
                path=path, mono=m
            )  # its first read of the segment: locked past the bound, nothing read before: no zero scale
    finally:
        fcntl.flock(holder, fcntl.LOCK_UN)
        os.close(holder)


def test_a_wrong_size_file_is_recreated_by_its_owner(tmp_path):
    path = str(tmp_path / "clock")
    with open(path, "wb") as f:
        f.write(b"garbage")
    c = Clock(path=path, mono=Mono())
    assert c.owner and os.path.getsize(path) == 96


def test_world_silence_counts_wall_seconds_since_the_publish():
    m = Mono()
    c = Clock(mono=m)
    assert c.world_silence() is None
    c.publish(0.0)
    m.t = 2.5
    assert c.world_silence() == pytest.approx(2.5)


def test_a_publish_of_an_unmoved_world_does_not_move_its_advance_instant():
    m = Mono()
    c = Clock(mono=m)
    c.publish(0.0)
    t = 0.0
    while (
        t < EMU_HANG - 1.0
    ):  # the emulator publishes every pass; its world does not move (a stall with its passes still running)
        t += 0.1
        m.t = t
        c.publish(0.0)
    assert c.world_silence() == pytest.approx(t)  # the silence counts from the last advance, not the last publish


def test_a_stalled_world_releases_the_cap_after_emu_hang_and_the_link_time_goes_on():
    m = Mono()
    c = Clock(mono=m)
    c.publish(0.0)
    m.t = 1.0
    held = c.now()
    assert c.held() and held == pytest.approx(AHEAD)
    reads = []
    for k in range(1, 120):  # publishes with no advance, past EMU_HANG, and the hub's read after each
        m.t = 1.0 + 0.1 * k
        c.publish(0.0)
        reads.append(c.now())
    silent = c.world_silence()
    assert silent is not None and silent > EMU_HANG and not c.held()
    steps = [b - a for a, b in itertools.pairwise(reads)]
    assert max(steps) <= 0.1 + 1e-9  # the release went on from the held time: no step longer than a read's gap
    assert reads[-1] > held + 1.0  # released: the link time goes on
    m.t += 0.5
    assert c.now() == pytest.approx(reads[-1] + 0.5)


def test_a_world_that_creeps_without_catching_up_is_released_at_hold_max():
    m = Mono()
    c = Clock(mono=m)
    c.publish(0.0)
    world, t = 0.0, 0.0
    while (
        t < HOLD_MAX + 1.0
    ):  # it advances a little every pass, but stays AHEAD behind the line (the scale is 1: the line is t)
        t += 0.1
        m.t = t
        world += 0.001
        c.publish(world)
    silent, behind = c.world_silence(), c.world_behind()
    assert silent is not None and silent < 0.2  # it moves
    assert (
        behind is not None and behind > HOLD_MAX and not c.held()
    )  # not caught up for HOLD_MAX: the cap is released, the watch judges the link


class _Log:
    def __init__(self):
        self.events = []

    def add(self, kind, **kw):
        self.events.append(kind)


def _wall_by_parts(c: Clock, dt: float) -> float:
    """What Clock.wall was before #406: held() and `scale`, each reading the segment."""
    if c.held():
        return HELD_POLL
    return dt / c.scale if c.scale > 0 else PAUSED_POLL


def test_wall_reads_the_segment_once_and_says_what_held_and_scale_say():
    """#406: Clock.wall is the emulator's wait for the clock, every pass; it takes the segment once, and answers as held() and `scale` did."""
    m = Mono()
    c = Clock(mono=m, scale=2.0)
    reads: list = []
    real = c.recs.read
    c.recs.read = lambda at: reads.append(at) or real(at)  # a test's count of the reads
    for step in range(5):
        if step == 1:
            c.publish(0.0)  # an emulator at world 0
        elif step == 2:
            m.t = 0.01  # its line (0.02) inside the cap (0.1): not held
        elif step == 3:
            m.t = 1.0  # the line far past it: held
        elif step == 4:
            c.pause(True)
        reads.clear()
        got = c.wall(1.0)
        assert reads.count(0) == 1, (step, reads)  # the segment once, whatever the cap says
        assert got == pytest.approx(_wall_by_parts(c, 1.0)), step
    assert got in (HELD_POLL, PAUSED_POLL)


def test_a_cached_progress_snapshot_cannot_rebase_a_clock_after_the_world_advanced(tmp_path):
    m = Mono()
    path = str(tmp_path / "clock")
    c = Clock(path=path, mono=m)
    other = Clock(path=path, mono=m)
    c.publish(0.0)
    c.now()  # cache both records
    m.t = 0.02
    other.publish(0.02)
    holder = os.open(path, os.O_RDWR)
    fcntl.flock(holder, fcntl.LOCK_EX)

    def release():
        time.sleep(0.005)
        fcntl.flock(holder, fcntl.LOCK_UN)

    thread = threading.Thread(target=release)
    thread.start()
    try:
        c.now()  # the cached world is old; a writer is holding the file
    finally:
        thread.join()
        os.close(holder)
    assert c.segment_version == 1
    assert c.now() == pytest.approx(0.02)


@pytest.mark.parametrize("changed", ["progress", "segment"])
def test_a_rebase_rejects_a_snapshot_replaced_after_it_was_read(tmp_path, changed):
    m = Mono()
    path = str(tmp_path / "clock")
    c = Clock(path=path, mono=m)
    other = Clock(path=path, mono=m)
    c.publish(0.0)
    segment, progress, fresh = c.recs.read_pair()
    assert fresh
    m.t = 0.02
    if changed == "progress":
        other.publish(0.02)
    else:
        assert other.recs.write(0, (0.02, m.t, 1.0))
    assert not c.recs.write_segment_if_pair(segment, progress, (AHEAD, m.t, 1.0))
    assert c.segment_version == (1 if changed == "progress" else 2)
    assert c.now() == pytest.approx(0.02 if changed == "progress" else AHEAD)
