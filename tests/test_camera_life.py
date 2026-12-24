"""The life of a held camera (#1970): who holds the subscription, in which order they come and go, and what each of them is left with. The camd is a
fake socket (tests/camdfake.py); the tick, the watchdog and the holders are the hub's own code on threads of their own, as the hub runs them."""

from __future__ import annotations

import os
import random
import sys
import threading
import time
from collections import Counter
from types import SimpleNamespace
from typing import Any, cast

import pytest

from host.served import realhold, realmodes, realsensor
from host.served.realsensor import RealSensor
from host.session.host import Hold as HoldMode
from tests.camdfake import Camd, lazy, silent_after, slow, until
from tests.livestub import host_stub, real_live, runner_stub, session_stub

BROKE = "camd closed the socket"


class Balancing:
    """A mode that drives on the camera's frames."""

    label = "balance"

    def __init__(self, k: int = 0):
        self.k, self.seen = k, 0

    def frame(self, f, host) -> None:
        self.seen += 1


class Hub:
    """The served machine's camera part: its tick (realsensor.poll_sensor under the runner's lock) and its watchdog (realhold.watch) on threads."""

    def __init__(self, camd: Camd, monkeypatch, tick_s: float = 0.001, watch_s: float = 0.002):
        self.camd, self.rows, self.said, self.ends, self.died = camd, [], [], [], []
        self.rs = RealSensor(lazy(camd), cast(Any, None), time.monotonic)
        host = host_stub(mode=HoldMode(), setpoint=None)
        host.power = "on"
        host.frame = lambda f: host.mode.frame and host.mode.frame(f, host)
        log = SimpleNamespace(add=lambda kind, **k: self.rows.append((kind, k)))
        self.runner = runner_stub(host=host, sensor=self.rs, log=log)
        self.live: Any = real_live(None, self.said.append)
        self.live.session = session_stub(host=host, runner=self.runner, log=log)
        self.live.spec = SimpleNamespace(kind="real")
        monkeypatch.setattr(realmodes, "finish_trial", lambda live, tr, mt, ended, *a: self.ends.append((tr.k, ended)))
        self.tick_s, self.watch_s, self.stop = tick_s, watch_s, threading.Event()
        self.threads = [threading.Thread(target=f, daemon=True) for f in (self._tick, self._watch)]

    def __enter__(self) -> Hub:
        for t in self.threads:
            t.start()
        return self

    def __exit__(self, *exc) -> None:
        self.stop.set()
        for t in self.threads:
            t.join(5.0)
        self.rs.close()
        self.camd.close()

    def _tick(self) -> None:
        try:
            while not self.stop.is_set():
                with self.runner.lock:
                    realsensor.poll_sensor(self.runner, self.rs)
                time.sleep(self.tick_s)
        except BaseException as e:  # noqa: BLE001 the host's death on the machine: the test's to see
            self.died.append(e)

    def _watch(self) -> None:
        while not self.stop.is_set():
            realhold.watch(self.live)
            time.sleep(self.watch_s)

    @property
    def mode(self) -> Any:
        return self.runner.host.mode

    def trial(self, k: int, secs: float = 60.0) -> str | None:
        """A trial installed as realmodes._start does: the camera held and waited for, then the mode, the trial and its hold in one section. -> why not."""
        hold = self.rs.hold()
        if (why := self.rs.wait_ready()) is not None:
            hold.release()
            return why
        end = time.monotonic() + secs
        with self.runner.lock:
            self.runner.host.mode = Balancing(k)
            live = self.live
            live.trials.trial = SimpleNamespace(k=k, over=lambda t: time.monotonic() >= end, stage="s", mode="balance", record=None, ctl="")
            live.trials.mark, live.trials.sig = self.runner.mark(), "sig"
            live.trials.camera = hold
        return None

    def look(self) -> str | None:
        """A `sense`: held, waited for, left to linger (host/served/realball.py). -> why there was none."""
        hold = self.rs.hold(run=False)
        if (why := self.rs.wait_ready()) is not None:
            hold.release()
            return why
        self.rs.linger(hold)
        return None


def readers() -> list[threading.Thread]:
    return [t for t in threading.enumerate() if t.name in ("remote-sensor", "remote-open")]


def test_a_hold_taken_while_the_last_one_lets_go_gets_a_camera(monkeypatch):
    """The last release counts itself out and then closes the connection, in two steps: a look or a trial that comes between them finds a connection
    that is there, opens none, and has it closed under it."""
    camd = Camd()
    rs = RealSensor(lazy(camd), cast(Any, None), time.monotonic)
    one = rs.hold()
    assert until(lambda: rs.poll() is not None and rs.state == "live")
    drop, two = rs.sensor._drop, []

    def another_comes_first():
        rs.sensor._drop = drop
        two.append(rs.hold())
        drop()

    rs.sensor._drop = another_comes_first
    one.release()
    got = until(lambda: rs.poll() is not None and rs.state == "live", 2.0)
    assert got, f"held by {rs.sensor.wants}, state {rs.state}, fault {rs.fault}: no camera and no reason"
    rs.close()


def test_a_hold_taken_as_an_abandoned_open_gives_up_gets_a_camera():
    """camd's answer comes when nobody wants it any more: it is closed, and only then the open is said to be over. A look that comes between takes it
    for one that is still opening."""
    camd = Camd()
    s = lazy(camd)
    connect, again = s._connect, threading.Event()

    def abandoned():
        connect()
        if not again.is_set():
            again.set()
            s.acquire()

    s._connect = abandoned
    s.acquire()
    s.release()
    assert again.wait(5.0)
    assert until(lambda: s.phase == "live", 2.0), f"held by {s.wants}, phase {s.phase}, open_error {s.open_error}"
    s.stop()


def test_a_trial_that_replaces_a_trial_leaves_no_hold_of_the_first(monkeypatch):
    """A Balance asked for while one runs on a still plate is installed over it (host/served/realmodes.py start: no gate asks for a trial)."""
    with Hub(Camd(), monkeypatch) as hub:
        assert hub.trial(1) is None and hub.trial(2) is None
        hub.live.hold("the end of the second")
        assert until(lambda: len(hub.ends) == 1)
        assert hub.rs.sensor.wants == 0 and hub.rs.state == "idle", (hub.rs.sensor.wants, hub.rs.state)


@pytest.mark.parametrize("by_run", [True, False])
def test_breaks_and_new_opens_leave_no_thread_no_socket_and_no_second_connection(monkeypatch, by_run):
    with Hub(Camd(), monkeypatch) as hub:
        assert hub.look() is None  # (the first of everything is loaded)
        hub.rs.unlinger()
        assert until(lambda: not readers() and hub.camd.subscribers == 0)
        fds, n = len(os.listdir("/dev/fd")), 60
        for k in range(n):
            assert (hub.trial(k) if by_run else hub.look()) is None
            hub.camd.drop()
            assert until(lambda: hub.rs.state == "idle"), (k, hub.rs.report())
        assert until(lambda: not readers() and hub.camd.subscribers == 0), readers()
        assert until(lambda: len(os.listdir("/dev/fd")) <= fds), (fds, len(os.listdir("/dev/fd")))
        assert hub.camd.opened == n + 1 and hub.camd.most == 1 and not hub.died
        assert hub.rs.sensor.wants == hub.rs.runs == 0 and hub.rs.lingering is None
        assert until(lambda: len(hub.ends) == (n if by_run else 0))
        assert hub.ends == ([(k, f"the camera stopped: {BROKE}") for k in range(n)] if by_run else [])


def test_the_reason_is_one_in_the_log_the_verdict_and_the_word_to_the_pages(monkeypatch):
    with Hub(Camd(), monkeypatch) as hub:
        assert hub.trial(1) is None
        hub.camd.drop()
        assert until(lambda: bool(hub.ends))
        why = f"the camera stopped: {BROKE}"
        assert hub.ends == [(1, why)] and hub.rows == [("camera_fault", {"why": BROKE}), ("watchdog_hold", {"why": why})]
        assert [m["message"] for m in hub.said if m.get("type") == "error"] == [f"holding: {why}"]
        assert hub.mode.label == "idle" and hub.rs.state == "idle"
        time.sleep(0.05)
        assert len(hub.ends) == 1 and len(hub.rows) == 2, "it ends once"


def test_a_slow_camera_ends_nothing(monkeypatch):
    """45 frames/s with gaps of 50 to 210 ms: never dead, never stale (STALE_S 0.25 s), the trial runs its time."""
    with Hub(Camd(slow), monkeypatch) as hub:
        assert hub.trial(1, secs=8.0) is None
        states: Counter[str] = Counter()
        while not hub.ends:
            states[hub.rs.state] += 1
            time.sleep(0.005)
        assert hub.ends == [(1, "done")] and hub.rows == [] and set(states) <= {"live", "idle", "stale"}, (hub.ends, hub.rows, states)
        print("states", dict(states), "frames", hub.rs.frames)
        assert hub.camd.opened == 1


def test_a_camera_that_gives_nothing_while_camd_answers_is_said_stale_and_ends_no_trial(monkeypatch):
    with Hub(Camd(silent_after(0.5)), monkeypatch) as hub:
        assert hub.trial(1, secs=3.0) is None
        assert until(lambda: hub.rs.state == "stale", 2.0) and hub.rs.fault is None
        time.sleep(1.0)
        assert hub.rs.state == "stale" and not hub.ends and isinstance(hub.mode, Balancing)
        assert until(lambda: bool(hub.ends)) and hub.ends == [(1, "done")] and hub.rows == []


def test_a_silence_of_half_a_second_is_the_end_and_the_next_look_opens_anew(monkeypatch):
    """The REAL loss of 12-25: camd sends nothing at all, and goes on after it on the same connection."""

    def pause():
        for _ in range(30):
            yield 0.01, "frame"
        yield 0.7, "frame"
        while True:
            yield 0.01, "frame"

    with Hub(Camd(pause), monkeypatch) as hub:
        assert hub.trial(1) is None
        assert until(lambda: bool(hub.ends)) and "no line from camd for 0.5 s" in hub.ends[0][1]
        seen = hub.rs.frames
        time.sleep(0.4)
        assert hub.rs.state == "idle" and hub.rs.frames == seen, "the frames of the broken connection reach nobody"
        assert hub.look() is None and hub.camd.opened == 2


@pytest.mark.parametrize("seed", range(6))
def test_any_order_of_looks_trials_breaks_and_stops_ends_each_trial_once_for_its_own_reason(monkeypatch, seed):
    """Looks on two threads, trials one after the other, camd broken at any moment, Stops and times up at any moment: each trial ends once; for its
    camera only when that broke while it held it; a trial that lost it and was not stopped says so; after it all, nothing is held or left open."""
    monkeypatch.setattr(realsensor, "LINGER_S", 0.02)
    monkeypatch.setattr(realsensor, "READY_S", 1.0)
    every = sys.getswitchinterval()
    sys.setswitchinterval(1e-6)
    try:
        _storm(monkeypatch, seed)
    finally:
        sys.setswitchinterval(every)


def _storm(monkeypatch, seed: int, secs: float = 25.0) -> None:
    r = random.Random(seed)
    camd = Camd()
    wait = RealSensor.wait_ready
    monkeypatch.setattr(RealSensor, "wait_ready", lambda self, timeout=1.0: wait(self, timeout))
    with Hub(camd, monkeypatch, tick_s=0.0005, watch_s=0.0005) as hub:
        done, refused, looks = threading.Event(), Counter(), Counter()

        def looker(rng: random.Random) -> None:
            while not done.is_set():
                looks[hub.look() or "ok"] += 1
                time.sleep(rng.uniform(0, 0.03))

        def breaker(rng: random.Random) -> None:
            while not done.is_set():
                time.sleep(rng.uniform(0, 0.12))
                camd.drop()

        others = [threading.Thread(target=f, args=(random.Random(seed * 10 + i),), daemon=True) for i, f in enumerate((looker, looker, breaker))]
        for t in others:
            t.start()
        k, told, end = 0, {}, time.monotonic() + secs
        while time.monotonic() < end:
            k += 1
            over = r.uniform(0.0, 0.08) if r.random() < 0.3 else 60.0
            if (why := hub.trial(k, over)) is not None:
                refused[why] += 1
                continue
            conn = hub.rs.sensor.gen
            stopped = False
            if r.random() < 0.4:
                time.sleep(r.uniform(0, 0.05))
                stopped = True
                hub.live.hold(stopped=True)
            assert until(lambda k=k: any(n == k for n, _ in hub.ends)), (k, over, stopped, hub.rs.report(), hub.rows[-4:])
            assert isinstance(hub.mode, HoldMode) and hub.live.trials.trial is None and hub.live.trials.camera is None
            told[k] = (over, stopped, conn)
        done.set()
        for t in others:
            t.join(5.0)
        hub.rs.unlinger()
        ends = Counter(n for n, _ in hub.ends)
        assert set(ends) == set(told) and set(ends.values()) == {1}, [n for n, c in ends.items() if c != 1]
        why = Counter(e.split(":")[0] for _, e in hub.ends)
        print(f"seed {seed}: {len(told)} trials, ended {dict(why)}, refused {dict(refused)}, looks {dict(looks)}, opened {camd.opened}, most at once {camd.most}")
        for n, e in hub.ends:
            over, stopped, _ = told[n]
            assert e.startswith("the camera stopped") or stopped or over < 60.0, (n, e, over, stopped)
        assert not hub.died, hub.died
        assert until(lambda: hub.rs.state == "idle" and not readers() and camd.subscribers == 0), (hub.rs.report(), readers())
        assert hub.rs.sensor.wants == hub.rs.runs == 0
        assert not [w for w in (*refused, *looks) if w.startswith("no frame within")], (refused, looks)
        assert hub.trial(0) is None, "a working camera after it all"
        hub.live.hold(stopped=True)


def test_trials_of_an_unbroken_camera_never_end_for_it(monkeypatch):
    """The same storm of Stops and times up with a camd that never breaks: no trial is told of a camera that stopped."""
    monkeypatch.setattr(realsensor, "LINGER_S", 0.02)
    r = random.Random(7)
    with Hub(Camd(), monkeypatch, tick_s=0.0005, watch_s=0.0005) as hub:
        for k in range(150):
            assert hub.trial(k, r.uniform(0, 0.02) if k % 2 else 60.0) is None
            if not k % 2:
                time.sleep(r.uniform(0, 0.01))
                hub.live.hold(stopped=True)
            assert until(lambda k=k: len(hub.ends) == k + 1)
        assert {e for _, e in hub.ends} <= {"done", "stopped"} and hub.rows == [] and not hub.died


def test_a_look_under_a_broken_trial_keeps_no_camera_from_the_next(monkeypatch):
    """The looks that share a trial's connection, one waiting and one lingering, as it breaks: the trial's end leaves none of their holds on it."""
    with Hub(Camd(), monkeypatch) as hub:
        assert hub.trial(1) is None and hub.look() is None and hub.look() is None
        assert hub.rs.sensor.wants == 2, "the trial and the newest look"
        hub.camd.drop()
        assert until(lambda: bool(hub.ends)) and until(lambda: hub.rs.state == "idle") and hub.rs.sensor.wants == 0
        assert hub.trial(2) is None and hub.camd.opened == 2
        hub.live.hold(stopped=True)


def test_a_session_closed_with_a_broken_camera_and_its_trial_lets_go_of_everything(monkeypatch):
    with Hub(Camd(), monkeypatch) as hub:
        assert hub.trial(1) is None
        hub.stop.set()
        for t in hub.threads:
            t.join(5.0)
        hub.camd.drop()
        assert until(lambda: hub.rs.fault is not None)
        hub.rs.close()
        assert hub.rs.fault is None and until(lambda: not readers())
        hub.live.hold("the device came back")
        assert hub.rs.sensor.wants == 0 and until(lambda: len(hub.ends) == 1)
        with pytest.raises(RuntimeError, match="closed"):
            hub.rs.hold()
