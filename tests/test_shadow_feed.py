"""The shadow's live feed without a plant (host/shadow/feed.py, attach.py): the switch (SP2_SHADOW, never on
the crank-level rig), the tap on the machine when it is on and off when it is not, one call at a time with the records and
the facts, the block's staleness, the verbs and their refusals. The child is a fake here."""

import concurrent.futures
import threading
import time
from concurrent.futures import Future
from types import SimpleNamespace

import pytest

from host.served import realcmd, realframe
from host.contract import verbs
from host.shadow import attach, feed


class Gate:
    def __init__(self):
        self.open = True

    def set(self):
        self.open = True

    def clear(self):
        self.open = False


class FakeWorker:
    def __init__(self, factory, *args, qos=None):
        self.factory, self.args, self.qos = factory, args, qos
        self.calls, self.closed = [], False
        self.gate = Gate()
        self.futures = []

    def call(self, name, *a):
        f = Future()
        self.calls.append((name, a))
        self.futures.append(f)
        return f

    def cancel(self, f):
        f.cancel()

    def close(self):
        self.closed = True


def fake_worker_of(f) -> FakeWorker:
    assert isinstance(f.worker, FakeWorker)
    return f.worker


def block_of(f) -> dict:
    b = f.block()
    assert b is not None
    return b


def fake_live(sim_kind="emu"):
    machine = SimpleNamespace(tap=None)
    session = SimpleNamespace(
        clock=SimpleNamespace(now=lambda: 1.0),
        machine=machine,
        host=SimpleNamespace(sync=SimpleNamespace(theta=0.25), cal=None),
        runner=SimpleNamespace(recent=lambda n=800: {"p99_ms": 1.0, "max_ms": 2.0, "overruns": 0}),
    )
    return SimpleNamespace(session=session, rig={"robot": "x"}, companions=[], shadow=None, spec=SimpleNamespace(kind=sim_kind))


@pytest.fixture
def fake_worker(monkeypatch):
    monkeypatch.setattr(feed, "Worker", FakeWorker)


def test_off_by_default_and_never_on_the_crank_rig(monkeypatch):
    monkeypatch.delenv("SP2_SHADOW", raising=False)
    assert feed.enabled("emu", "platform") is False
    monkeypatch.setenv("SP2_SHADOW", "1")
    assert feed.enabled("emu", "platform") and feed.enabled("real", "platform")
    assert not feed.enabled("emu", "crank-level")
    monkeypatch.setenv("SP2_SHADOW", "yes")
    with pytest.raises(ValueError, match="0 or 1"):
        feed.enabled("emu", "platform")


@pytest.mark.usefixtures("fake_worker")
def test_attach_adds_a_companion_only_when_enabled(monkeypatch):
    live = fake_live()
    monkeypatch.setenv("SP2_SHADOW", "0")
    assert attach.attach(live, "emu", "platform") is None and live.shadow is None and live.companions == []
    monkeypatch.setenv("SP2_SHADOW", "1")
    f = attach.attach(live, "emu", "platform")
    assert f is live.shadow and live.companions == [f]


@pytest.mark.usefixtures("fake_worker")
def test_the_tap_is_on_the_machine_while_on_and_off_costs_nothing(monkeypatch):
    live = fake_live()
    f = feed.ShadowFeed(live)
    f.start()
    assert live.session.machine.tap is f.tap and f.on and fake_worker_of(f).gate.open
    f.set(False)
    assert live.session.machine.tap is None and not f.on and fake_worker_of(f).gate.open is False and f.block() is None
    f.stop()
    assert f.worker is None


@pytest.mark.usefixtures("fake_worker")
def test_one_call_at_a_time_carries_the_records_and_the_facts(monkeypatch):
    live = fake_live()
    f = feed.ShadowFeed(live)
    f.start()
    f.tap.add(0, b"abc")  # DOWN
    f.tick()
    assert fake_worker_of(f).calls[0][0] == "feed"
    recs, info = fake_worker_of(f).calls[0][1]
    assert len(recs) == 1 and info["theta"] == 0.25 and info["cal"] is None and info["gap"] is False
    f.tick()  # the first call has not answered: no second one
    assert len(fake_worker_of(f).calls) == 1
    fake_worker_of(f).futures[0].set_result({"state": "tracking", "why": None, "t": 1.0})
    f.tick()
    assert len(fake_worker_of(f).calls) == 2
    f.stop()


@pytest.mark.usefixtures("fake_worker")
def test_block_is_lost_when_no_answer_for_the_stale_window(monkeypatch):
    live = fake_live()
    f = feed.ShadowFeed(live)
    f.start()
    f.set(True)
    assert block_of(f)["state"] == "lost" and block_of(f)["why"] == "no answer from the shadow"
    f.tick()
    fake_worker_of(f).futures[0].set_result({"state": "tracking", "why": None, "t": 2.0})
    f.tick()
    assert block_of(f)["state"] == "tracking"
    monkeypatch.setattr(feed.time, "perf_counter", lambda: time.monotonic() + 10.0)
    assert block_of(f)["state"] == "lost"  # an answer older than STALE_S
    f.stop()


@pytest.mark.usefixtures("fake_worker")
def test_frame_and_hello_carry_the_shadow_or_none(monkeypatch):
    live = fake_live()
    assert realframe._shadow_block(live) is None and realframe._shadow_hello(live) is None
    live.shadow = feed.ShadowFeed(live)
    live.shadow.set(True)
    assert realframe._shadow_hello(live) == {"on": True}
    assert block_of(live.shadow)["state"] == "lost"


def test_the_shadow_verb_is_a_free_row_on_every_machine():
    rows = {(v.type, v.action): v for v in verbs.rows() if v.type == "shadow"}
    assert set(rows) == {("shadow", "on"), ("shadow", "off")}
    for v in rows.values():
        assert v.lease == "free" and v.kinds == verbs.ANY_KIND and v.cli
    assert "shadow" in verbs.with_action()


@pytest.mark.usefixtures("fake_worker")
def test_realcmd_shadow_refuses_without_a_shadow_and_toggles_with_one(monkeypatch):
    live = fake_live()
    with pytest.raises(ValueError, match="SP2_SHADOW=0"):
        realcmd.shadow(live, {"action": "on"})
    live.shadow = feed.ShadowFeed(live)
    with pytest.raises(ValueError, match="on or off"):
        realcmd.shadow(live, {"action": "toggle"})
    realcmd.shadow(live, {"action": "on"})
    assert live.session.machine.tap is live.shadow.tap
    realcmd.shadow(live, {"action": "off"})
    assert live.session.machine.tap is None


def test_lateness_pauses_after_two_seconds_over_the_limit_not_before():
    g = feed.Lateness(1.0, 0)  # limit: max(1.5, 1.1) = 1.5 ms
    assert g.update(0.0, 5.0, 0) is None
    assert g.update(1.9, 5.0, 0) is None
    assert g.update(2.0, 5.0, 0) == "pause" and g.why is not None and "tick p99" in g.why


def test_lateness_a_dip_under_the_limit_restarts_the_clock():
    g = feed.Lateness(1.0, 0)
    g.update(0.0, 5.0, 0)
    g.update(1.0, 1.0, 0)  # back under: the two seconds start again
    assert g.update(2.5, 5.0, 0) is None and g.update(4.5, 5.0, 0) == "pause"


def test_lateness_a_new_overrun_pauses_at_once():
    g = feed.Lateness(1.0, 3)
    assert g.update(0.0, 1.0, 3) is None
    assert g.update(0.1, 1.0, 4) == "pause" and g.why == "the tick overran its period"


def test_lateness_resumes_after_ten_seconds_calm_and_a_relapse_restarts_it():
    g = feed.Lateness(1.0, 0)
    g.update(0.0, 5.0, 0)
    assert g.update(2.0, 5.0, 0) == "pause"
    assert g.update(3.0, 1.0, 0) is None  # calm (under 1.2 ms) from here
    assert g.update(12.0, 1.0, 0) is None  # 9 s: not yet
    assert g.update(13.0, 1.5, 0) is None  # a relapse (not under 1.2): the calm restarts
    assert g.update(14.0, 1.0, 0) is None
    assert g.update(24.0, 1.0, 0) == "resume" and g.why is None


def test_lateness_decides_nothing_without_readings_and_its_limit_has_a_floor():
    g = feed.Lateness(None, 0)  # a baseline of 0: the limit is baseline + 0.1 ms
    assert g.update(0.0, None, 0) is None and g.update(9.0, None, 0) is None
    assert g.limit == pytest.approx(0.1)
    assert g.update(0.0, 0.5, 0) is None and g.update(2.0, 0.5, 0) == "pause"


@pytest.mark.usefixtures("fake_worker")
def test_the_feed_pauses_its_tap_and_gate_on_lateness_and_says_so(monkeypatch):
    live = fake_live()
    late = {"p99": 0.4, "over": 0}
    live.session.runner.recent = lambda n=800: {"p99_ms": late["p99"], "max_ms": 1.0, "overruns": late["over"]}
    clock = {"t": 100.0}
    monkeypatch.setattr(feed.time, "perf_counter", lambda: clock["t"])
    f = feed.ShadowFeed(live)
    f.start()  # the baseline: p99 0.4 ms, so the limit is 0.6 ms
    assert f.lateness is not None and f.lateness.limit == pytest.approx(0.6)
    late["p99"] = 5.0
    for step in range(3):  # 2 s over the limit
        clock["t"] = 100.0 + step
        f.tick()
    assert live.session.machine.tap is None and fake_worker_of(f).gate.open is False
    assert f.lateness is not None and block_of(f) == {"state": "paused", "why": f.lateness.why, "t": None}
    late["p99"] = 0.2
    for step in range(12):  # 11 s calm (under 1.2 × 0.4 ms = 0.48 ms)
        clock["t"] = 103.0 + step
        f.tick()
    assert live.session.machine.tap is f.tap and fake_worker_of(f).gate.open is True
    name, (_recs, info) = fake_worker_of(f).calls[-1]  # the resume's first call says the records it missed are gone
    assert name == "feed" and info["gap"] is True
    assert f.lateness is not None and f.lateness.why is None
    f.stop()


@pytest.mark.usefixtures("fake_worker")
def test_lateness_is_disarmed_while_the_machine_is_off(monkeypatch):
    """A late tick drives nothing while the G474 says off: overruns then (the host's load, measured on felix 11-30: 3.3/s with the shadow
    paused and p99 0.13 ms) do not pause it, and a feed paused while on resumes, re-anchored, once the machine is off."""
    live = fake_live()
    late, power = {"over": 0}, {"state": "on"}
    live.session.runner.recent = lambda n=800: {"p99_ms": 0.1, "max_ms": 1.0, "overruns": late["over"]}
    live.session.status = lambda: SimpleNamespace(state=power["state"])
    f = feed.ShadowFeed(live)
    f.start()
    late["over"] = 1
    f.tick()
    assert block_of(f)["state"] == "paused" and live.session.machine.tap is None  # on: the lateness pause as written
    power["state"] = "off"
    f.tick()
    assert live.session.machine.tap is f.tap and fake_worker_of(f).gate.open is True
    assert fake_worker_of(f).calls[-1][1][1]["gap"] is True
    late["over"] = 9
    fake_worker_of(f).futures[-1].set_result(None)
    f.tick()
    assert f.lateness is not None and f.lateness.why is None and live.session.machine.tap is f.tap
    power["state"] = "on"  # the overruns while off are not counted once on again
    f.tick()
    assert f.lateness.why is None
    f.stop()


@pytest.mark.usefixtures("fake_worker")
def test_set_off_drops_in_flight_answer_and_re_on_ignores_stale_generation(monkeypatch):
    """N3: a worker answer from before set(False) must not repopulate `last` after set(False) or after a later set(True)."""
    monkeypatch.setattr(feed, "FEED_HZ", 1e-3)
    live = fake_live()
    f = feed.ShadowFeed(live)
    f.start()
    w = fake_worker_of(f)
    monkeypatch.setattr(w, "cancel", lambda _fut: None)  # simulate a worker answer already in flight that finishes despite cancel
    f.tick()
    old_fut = w.futures[0]
    f.tap.add(0, b"stale-before-off")
    f.set(False)
    assert f.pending is None and f.last is None and f.error is None and live.session.machine.tap is None
    f.set(True)
    old_fut.set_result({"state": "tracking", "why": None, "t": 1.0})
    assert f.last is None and block_of(f)["state"] == "lost"
    # Fresh call on the new generation reports gap=True (off->on discontinuity) and drops pre-off tap records.
    f.tick()
    name, (recs, info) = w.calls[-1]
    assert name == "feed" and recs == [] and info["gap"] is True
    w.futures[-1].set_result({"state": "tracking", "why": None, "t": 3.0})
    assert block_of(f)["t"] == 3.0
    f.stop()


@pytest.mark.usefixtures("fake_worker")
def test_set_off_during_worker_call_cancels_new_future_and_leaves_pending_none(monkeypatch):
    """N3: if set(False) runs while worker.call() is in flight, the returned future is cancelled and never installed as pending."""
    monkeypatch.setattr(feed, "FEED_HZ", 1e-3)
    live = fake_live()
    f = feed.ShadowFeed(live)
    f.start()
    w = fake_worker_of(f)
    orig_call = w.call
    entered, release = threading.Event(), threading.Event()

    def slow_call(name, *args):
        entered.set()
        assert release.wait(5.0)
        return orig_call(name, *args)

    monkeypatch.setattr(w, "call", slow_call)
    f.tap.add(0, b"payload")
    t = threading.Thread(target=f.tick)
    t.start()
    assert entered.wait(5.0)
    f.set(False)
    release.set()
    t.join(5.0)
    assert not t.is_alive()
    assert f.pending is None and f.last is None and live.session.machine.tap is None
    assert w.futures[-1].cancelled()
    assert f.gap is True
    f.stop()


@pytest.mark.usefixtures("fake_worker")
def test_stop_prevents_late_start_or_set_true_from_leaking_worker_or_tap(monkeypatch):
    """N3: stop() during start() closes the newly created worker and leaves tap detached; set(True) after stop() is ignored."""
    monkeypatch.setattr(feed, "FEED_HZ", 1e-3)
    live = fake_live()
    f = feed.ShadowFeed(live)
    created: list[FakeWorker] = []
    entered, release = threading.Event(), threading.Event()

    def slow_worker(factory, *args, qos=None):
        w = FakeWorker(factory, *args, qos=qos)
        created.append(w)
        entered.set()
        assert release.wait(5.0)
        return w

    monkeypatch.setattr(feed, "Worker", slow_worker)
    t = threading.Thread(target=f.start)
    t.start()
    assert entered.wait(5.0)
    f.stop()
    release.set()
    t.join(5.0)
    assert not t.is_alive()
    assert len(created) == 1 and created[0].closed is True
    assert f.worker is None and not f.on and live.session.machine.tap is None
    f.set(True)
    assert not f.on and live.session.machine.tap is None


@pytest.mark.usefixtures("fake_worker")
def test_set_off_beats_concurrent_tick_and_block_stress(monkeypatch):
    """N3: concurrent tick(), set(True/False), worker completions, and block() reads never raise or leave tap attached while off."""
    monkeypatch.setattr(feed, "FEED_HZ", 1e-3)
    live = fake_live()
    f = feed.ShadowFeed(live)
    f.start()
    w = fake_worker_of(f)
    errors: list[BaseException] = []
    done = threading.Event()

    def ticker():
        try:
            while not done.is_set():
                f.tick()
                for fut in list(w.futures[-4:]):
                    if not fut.done():
                        try:
                            fut.set_result({"state": "tracking", "why": None, "t": 1.0})
                        except concurrent.futures.InvalidStateError:
                            pass
        except BaseException as e:
            errors.append(e)

    def toggler():
        try:
            for _ in range(80):
                f.set(False)
                f.block()
                f.set(True)
                f.block()
        except BaseException as e:
            errors.append(e)
        finally:
            done.set()

    threads = [threading.Thread(target=ticker), threading.Thread(target=toggler)]
    for t in threads:
        t.start()
    for t in threads:
        t.join(10.0)
        assert not t.is_alive()
    f.set(False)
    assert not errors
    assert live.session.machine.tap is None and f.pending is None and f.block() is None
    f.stop()


@pytest.mark.usefixtures("fake_worker")
def test_worker_call_exception_restores_gap_and_resets_dispatching(monkeypatch):
    """N3 R2: if worker.call() raises after draining tap, gap is restored and subsequent ticks can still dispatch."""
    monkeypatch.setattr(feed, "FEED_HZ", 1e-3)
    live = fake_live()
    f = feed.ShadowFeed(live)
    f.start()
    w = fake_worker_of(f)
    orig_call = w.call
    boom = {"fail": True}

    def flaky_call(name, *args):
        if boom["fail"]:
            boom["fail"] = False
            raise RuntimeError("pipe broken")
        return orig_call(name, *args)

    monkeypatch.setattr(w, "call", flaky_call)
    f.tap.add(0, b"dropped-by-error")
    with pytest.raises(RuntimeError, match="pipe broken"):
        f.tick()
    assert f.gap is True and f.pending is None
    f.tick()
    assert len(w.calls) == 1 and w.calls[0][1][1]["gap"] is True
    f.stop()


@pytest.mark.usefixtures("fake_worker")
def test_out_of_order_answer_within_same_generation_does_not_clobber_newer(monkeypatch):
    """N3 R2: an older future finishing after a newer dispatch in the same generation must not overwrite `last`."""
    monkeypatch.setattr(feed, "FEED_HZ", 1e-3)
    live = fake_live()
    f = feed.ShadowFeed(live)
    f.start()
    w = fake_worker_of(f)
    # Capture two calls without cancelling the first: force tick() to dispatch a second call after first finishes on a delayed callback.
    delayed: list = []
    orig_call = w.call

    class _DelayedFuture(Future):
        def add_done_callback(self, fn):
            delayed.append((self, fn))

    def first_delayed(name, *args):
        if not w.futures:
            fut = _DelayedFuture()
            w.calls.append((name, args))
            w.futures.append(fut)
            return fut
        return orig_call(name, *args)

    monkeypatch.setattr(w, "call", first_delayed)
    f.tick()
    fut1 = w.futures[0]
    fut1.set_result({"state": "tracking", "why": None, "t": 1.0})  # done() is True, callback deferred
    f.tick()
    fut2 = w.futures[1]
    fut2.set_result({"state": "tracking", "why": None, "t": 2.0})
    assert block_of(f)["t"] == 2.0
    # Now deliver fut1's delayed callback out of order: must NOT overwrite t=2.0 with t=1.0.
    for fut, fn in delayed:
        fn(fut)
    assert block_of(f)["t"] == 2.0
    f.stop()


@pytest.mark.usefixtures("fake_worker")
def test_run_thread_does_not_write_stale_error_after_toggle(monkeypatch):
    """N3 R2: if tick() raises on the feed thread after set(False)+set(True) bumped generation, stale error is ignored."""
    monkeypatch.setattr(feed, "FEED_HZ", 200.0)
    live = fake_live()
    f = feed.ShadowFeed(live)
    entered, release, done_exc = threading.Event(), threading.Event(), threading.Event()
    called = {"n": 0}

    def failing_tick():
        called["n"] += 1
        if called["n"] == 1:
            entered.set()
            assert release.wait(5.0)
            done_exc.set()
            raise RuntimeError("stale boom")

    monkeypatch.setattr(f, "tick", failing_tick)
    f.start()
    assert entered.wait(5.0)
    f.set(False)
    f.set(True)
    release.set()
    assert done_exc.wait(5.0)
    time.sleep(0.02)
    assert f.error is None
    f.stop()
