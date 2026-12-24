"""#1936: a camera frame is read against the setpoint of its own time, which the daemon's tape tells tick by tick (host/served/rtrun.py mirror_host,
host/session/heard.py), not against the telemetry's, one tick in 16. When the tape stalls the telemetry's ticks still say where the plate went; when both do, or
the link has a time, the pose is worked out from what the daemon was asked for, and how far the nearest tick is is said: an old one is never read as the plate's.

The daemon is played here: `Daemon` runs a tick of a balance's motion every 1.25 ms and sends what it says the way it does (tape in batches, telemetry on a stream
of its own), and the runner is the product's."""

from __future__ import annotations

import math
import threading
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from types import SimpleNamespace

import numpy as np
import pytest

from host.link.calmodel import IDENTITY
from host.rtclient.protocol import FLAG_LINK_UP, TapeSample, Telemetry
from host.served.rtrun import RtRunner
from host.session import heard
from host.session.brake import Brake, stop_mode
from host.session.host import LAG, Follow, Hold, Host
from core.rig import rig_of
from tests.livestub import resting_machine
from tests.manualclock import ManualClock
from tests.rtstub import rt_machine
from tests.waiting import wait_until

RATE, STRIDE = 800.0, 16
P = 1 / RATE
LATE = 0.0246  # s: a frame is that old when the host has it (REAL's camera)


def plate(t: float) -> np.ndarray:
    """The setpoint of the tick at t: a balance's tilt, turning at up to 70 deg/s."""
    w = 2 * math.pi * 2
    return np.array([0.0, 0.0, 30.0, 4.0 * math.sin(w * t), 4.0 * math.cos(w * t), 0.0])


class Daemon:
    """One host with a runner on it, and the ticks of the daemon behind it. `tape`, `telemetry`: whether a stream says anything; `batch`: ticks a tape batch."""

    def __init__(self, batch: int = 8, move: Callable[[float], np.ndarray] = plate) -> None:
        self.clock = ManualClock(5.0)
        self.host = Host(rig_of(), RATE)
        self.machine = rt_machine(IDENTITY, clock=self.clock)
        self.rows: list[tuple[str, dict]] = []
        log = SimpleNamespace(add=lambda what, **row: self.rows.append((what, row)))
        self.runner = RtRunner(self.host, self.machine, self.clock, rate=RATE, log=log)
        self.batch, self.move, self.n, self.tape, self.telemetry, self.timed = batch, move, 0, True, True, True
        self.kept: list[TapeSample] = []

    def tick(self) -> None:
        t, zeros = self.clock.now(), (0.0,) * 6
        pose, link_s = tuple(float(x) for x in self.move(t)), t if self.timed else math.nan
        self.n += 1
        if self.tape:
            self.kept.append(TapeSample(t, zeros, zeros, self.n, 5, 0x3F, zeros, link_s, pose))
            if len(self.kept) >= self.batch:
                self.runner.on_tape(self.kept)
                self.kept = []
        if self.telemetry and self.n % STRIDE == 0:
            snap = Telemetry(
                t_s=t,
                state="on",
                board_state="on",
                mode_kind="pose",
                qok=0x3F,
                flags=FLAG_LINK_UP,
                drives=("on",) * 6,
                pose=pose,
                q_cmd=zeros,
                q_read=zeros,
                theta_s=0.0,
                jitter_p50_ms=0.0,
                jitter_p99_ms=0.0,
                jitter_max_ms=0.0,
                ticks=self.n,
                overruns=0,
                trips=0,
                cfg=0,
                t_read=zeros,
                board_now_s=t,
                board_off_s=0.0,
                link_s=link_s,
                spacing_violations=0,
                relabels=(0,) * 6,
                fw=1,
            )
            self.machine.handle_telemetry(snap)
            self.runner.on_telemetry(snap)
        self.clock.sleep(P)

    def run(self, dur: float, each: int = 4) -> list[tuple[float, tuple[np.ndarray, float] | None]]:
        """`dur` s on, the runner's loop every `each` ticks, which asks for the way the plate goes: (exposure s, the pose believed then and s to the
        nearest tick) of a frame that arrives at each of its passes."""
        out = []
        for _ in range(round(dur / P)):
            self.tick()
            if self.n % each == 0:
                self.runner.mirror_host()
                now = self.clock.now()
                heard.ask(self.host.asked, now, list(self.move(now + each / 2 * P + 2 / heard.STREAM_OMEGA)))
                out.append((now - LATE, self.host.pose_at(now - LATE)))
        return out


def _off(t: float, at: tuple[np.ndarray, float] | None) -> float:
    """deg: the pose believed at t against the setpoint LAG before, where the drives have the plate."""
    assert at is not None, t
    return float(np.hypot(*(at[0] - plate(t - LAG))[3:5]))


ONE_TICK = 4 * 2 * math.pi * 2 * P  # deg: as far as the plate turns in a tick (the setpoint stands until the next)


def test_a_frame_is_read_against_the_setpoint_of_its_own_time():
    d = Daemon()
    d.run(0.1)
    seen = d.run(1.0)
    assert max(_off(t, x) for t, x in seen) < 1.1 * ONE_TICK  # (0.06 deg; the last telemetry's: up to 1 deg)
    assert all(x is not None and x[1] == 0 for _, x in seen)


def test_with_the_tape_stalled_the_pose_is_on_the_way_between_two_telemetry_ticks():
    d = Daemon()
    d.run(0.2)
    d.tape = False
    seen = d.run(1.0)
    assert max(_off(t, x) for t, x in seen) < 1.1 * ONE_TICK
    ages = [abs(x[1]) for _, x in seen[20:] if x is not None]
    assert (
        max(ages) <= STRIDE / 2 * P + 1e-9 and np.mean(ages) > 2 * P
    )  # (told as worked out, from a tick 10 ms away at most)


def test_with_no_word_of_the_ticks_the_pose_goes_as_what_was_asked_and_its_age_is_said_until_they_come_back():
    d = Daemon()
    d.run(0.2)
    last = d.host.ticks[-1][0]
    d.tape = d.telemetry = False
    silent = d.run(0.3)
    for t, x in silent:
        assert x is not None and x[1] == pytest.approx(
            min(0.0, last - (t - LAG)) if t - LAG > last + 2 * P else 0.0, abs=1e-6
        )
    assert silent[-1][1] is not None and silent[-1][1][1] < -0.25
    assert max(_off(t, x) for t, x in silent) < 1.5 * ONE_TICK  # (the plate went half a turn: up to 8 deg)
    d.tape = d.telemetry = True
    d.run(LATE + LAG + 0.03)
    back = d.run(0.2)
    assert max(_off(t, x) for t, x in back) < 1.1 * ONE_TICK and all(x is not None and x[1] == 0 for _, x in back)


def _streaming() -> tuple[RtRunner, ManualClock, list[tuple[float, list[float]]]]:
    """A runner whose daemon takes everything, and what poses it was sent: (when, pose)."""
    clock, sent, host = ManualClock(5.0), [], Host(rig_of(), RATE)
    client = SimpleNamespace(
        connected=True,
        rpc=lambda *_, **__: "ok",
        send_pose_target=lambda pose, ttl: sent.append((clock.now(), list(pose))),
    )
    host.power = "on"
    machine = resting_machine(client=client, resume_motion=lambda cone=None: None)
    return RtRunner(host, machine, clock, rate=RATE), clock, sent


def test_what_one_stream_sent_the_daemon_is_kept_as_asked_and_a_pose_a_stop_held_back_is_not(monkeypatch):
    runner, clock, sent = _streaming()
    for mode in (Follow(lambda t: plate(t) + 5.0), Follow(plate)):
        runner.host.mode = mode
        for _ in range(4):
            runner.forward_mode()
            clock.sleep(0.005)
    decide = runner.decide_forward_mode

    def then_a_stop():
        decided = decide()
        runner.freeze_trim()
        return decided

    monkeypatch.setattr(runner, "decide_forward_mode", then_a_stop)
    runner.forward_mode()
    assert len(sent) == 8 and [(t, list(pose)) for t, pose in runner.host.asked] == sent[4:]
    runner.host.mode = Hold(plate(5.0))
    decide()
    assert not runner.host.asked  # (the stream is over: the plate goes there no more)


def test_with_no_tick_the_pose_is_not_known():
    d = Daemon()
    assert d.host.pose_at(5.0) is None and d.host.belief(5.0) is None


@pytest.mark.parametrize("held", [8, 64])
def test_a_tape_that_comes_late_goes_to_the_place_of_its_time(held):
    """`held` ticks of the tape are kept back (80 ms), then come all at once: the frames read meanwhile had the telemetry's, those after have the tape's."""
    d = Daemon(batch=held)
    d.run(0.2)
    assert max(_off(t, x) for t, x in d.run(1.0)) < 1.1 * ONE_TICK
    times = [t for t, _ in d.host.ticks]
    assert times == sorted(times) and np.diff(times).min() > 0.5 * P


def test_after_the_runner_was_held_up_the_history_is_the_last_of_what_it_missed():
    d = Daemon()
    d.run(0.2)
    d.run(0.5, each=400)  # (one pass in 0.5 s)
    assert max(_off(t, x) for t, x in d.run(0.1)) < 1.1 * ONE_TICK


def test_a_tick_with_no_link_time_leaves_no_history_a_stop_would_brake_from() -> None:
    """#1327 (fw-safety R1 B1): while the link time is unknown (NaN link_s) the daemon may still move the setpoint, so the setpoint history
    (host.ticks, timed by link time) must not stand as now: a stop then holds where the setpoint is, never brakes back from the last timed
    ticks."""
    d = Daemon()
    d.run(0.1)
    d.host.mode = Follow(plate)  # (a run under way: what a stop brakes)
    assert isinstance(stop_mode(d.host), Brake)  # moving: two timed ticks a stop would brake from
    d.timed = False  # the link time is lost while the setpoint goes on
    d.run(0.02)
    mode = stop_mode(d.host)
    assert not isinstance(mode, Brake) and np.allclose(mode.target, d.host.setpoint), (type(mode), mode.target)


def test_a_tape_from_before_the_link_time_was_lost_is_not_read_as_now():
    """Its ticks would be the last two a stop brakes from, while the setpoint went on (#1327)."""
    d = Daemon(batch=1000)
    d.run(0.2)
    before, d.kept, d.timed = d.kept, [], False
    d.run(0.1)
    d.runner.on_tape(before)
    d.runner.mirror_host()
    assert not d.host.ticks and d.host.pose_at(d.clock.now() - LATE) is None
    d.host.mode = Follow(plate)  # (a run under way: what a stop brakes)
    assert not isinstance(stop_mode(d.host), Brake)


def test_a_stop_brakes_at_the_speed_of_the_last_two_ticks_whichever_stream_brought_them():
    """The crank angles kept beside the setpoint are the last telemetry's: read against a tape tick, up to 16 ticks of way were taken for one."""
    d = Daemon(move=lambda t: np.array([0.0, 0.0, 30.0 * t - 150.0, 0.0, 0.0, 0.0]))  # 30 mm/s, from home
    d.host.mode = Follow(plate)  # (a run under way: what a stop brakes)
    speeds = []
    for _ in range(40):
        d.run(4 * P)
        if len(d.host.ticks) >= 2:
            brake = stop_mode(d.host)
            assert isinstance(brake, Brake)
            speeds.append((float(brake.u0[2]), brake.T))
    assert [v for v, _ in speeds] == pytest.approx([30.0] * len(speeds), rel=1e-6)
    assert max(T for _, T in speeds) < 1.1 * min(T for _, T in speeds)


def test_a_stop_of_a_move_that_speeds_up_brakes_from_the_speed_it_had_last():
    d = Daemon(move=lambda t: np.array([0.0, 0.0, 100.0 * (t - 5.0) ** 2, 0.0, 0.0, 0.0]))
    d.host.mode = Follow(plate)  # (a run under way: what a stop brakes)
    d.run(0.2)
    brake, last = stop_mode(d.host), d.host.ticks[-1][0]
    assert isinstance(brake, Brake) and brake.u0[2] == pytest.approx(200.0 * (last - P / 2 - 5.0), rel=1e-6)


def test_a_stop_with_one_tick_known_holds_the_setpoint():
    d = Daemon()
    d.tape = False
    d.run(STRIDE * P)
    d.host.mode = Follow(plate)  # (a run under way: what a stop brakes)
    assert len(d.host.ticks) == 1
    mode = stop_mode(d.host)
    assert not isinstance(mode, Brake) and np.allclose(mode.target, d.host.setpoint)


def test_once_the_link_time_is_back_the_tape_is_heard_again_and_nothing_from_before_it_was_lost():
    d = Daemon()
    d.run(0.2)
    d.timed = False
    d.run(0.1)
    d.timed, back = True, d.clock.now()
    d.run(0.05)
    times = [t for t, _ in d.host.ticks]
    assert times[0] >= back and len(times) > STRIDE and np.diff(times).max() < 1.5 * P


def _waits_for(held, step: Callable[[], object]) -> bool:
    """Whether `step`, on a thread of its own, stands while this one is in `held`; it ends once that is let go."""
    other = threading.Thread(target=step, daemon=True)
    with held:
        other.start()
        other.join(0.2)
        waited = other.is_alive()
    other.join(5.0)
    assert not other.is_alive()
    return waited


@contextmanager
def _link_in_a_batch(d: Daemon) -> Iterator[None]:
    """The link's thread in the middle of a batch of the tape: it stands where it writes a recording's log."""
    there, go = threading.Event(), threading.Event()
    d.runner.set_recording(SimpleNamespace(append=lambda row: (there.set(), go.wait(5.0))))
    link = threading.Thread(target=lambda: [d.tick() for _ in range(d.batch)], daemon=True)
    link.start()
    try:
        assert there.wait(5.0)
        yield
    finally:
        go.set()
        link.join(5.0)


def test_the_ticks_change_hands_under_the_locks_and_the_link_never_waits_for_the_runners_loop():
    """A list is not changed while another thread goes through it: the tape's waiting ticks (the link's thread writes, the runner's takes), the history (the
    runner's writes, a stop goes through it). The link's thread holds up every message behind it, so it takes no lock a tick is worked under."""
    d = Daemon(batch=4)
    d.run(0.1)
    for _ in range(d.batch):
        d.tick()  # (a batch of the tape, no telemetry)
    assert _waits_for(d.runner.lock, d.runner.mirror_host)
    assert _waits_for(_link_in_a_batch(d), d.runner.mirror_host)
    assert not _waits_for(d.runner.lock, lambda: d.runner.on_tape([]))


def test_what_was_asked_changes_hands_under_the_lock_too_and_the_pose_is_sent_without_it(monkeypatch):
    """The ball's read goes through it on another thread."""
    runner, _, sent = _streaming()
    monkeypatch.setattr(runner, "decide_forward_mode", lambda: (None, False, [0.0] * 6, None, None, False))
    with runner.lock:
        other = threading.Thread(target=runner.forward_mode, daemon=True)
        other.start()
        wait_until(lambda: sent, 2.0)
        other.join(0.2)
        assert other.is_alive() and not runner.host.asked
    other.join(5.0)
    assert len(sent) == len(runner.host.asked) == 1
