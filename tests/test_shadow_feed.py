"""The shadow's live feed without a plant (host/shadow/feed.py, attach.py; docs/unify-plan/05 P2.4c): the switch (SP2_SHADOW, never on
the sim or the crank-level rig), the tap on the machine when it is on and off when it is not, one call at a time with the records and
the facts, the block's staleness, the verbs and their refusals. The child is a fake here."""

import time
from concurrent.futures import Future
from types import SimpleNamespace

import pytest

from host.served import realcmd, realframe
from host import verbs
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
    session = SimpleNamespace(clock=SimpleNamespace(now=lambda: 1.0), machine=machine,
                              host=SimpleNamespace(sync=SimpleNamespace(theta=0.25), cal=None),
                              runner=SimpleNamespace(recent=lambda n=800: {"p99_ms": 1.0, "max_ms": 2.0, "overruns": 0}))
    return SimpleNamespace(session=session, rig={"robot": "x"}, companions=[], shadow=None, spec=SimpleNamespace(kind=sim_kind))


@pytest.fixture
def fake_worker(monkeypatch):
    monkeypatch.setattr(feed, "Worker", FakeWorker)


def test_off_by_default_and_never_on_the_sim_or_the_crank_rig(monkeypatch):
    monkeypatch.delenv("SP2_SHADOW", raising=False)
    assert feed.enabled("emu", "platform") is False
    monkeypatch.setenv("SP2_SHADOW", "1")
    assert feed.enabled("emu", "platform") and feed.enabled("real", "platform")
    assert not feed.enabled("sim", "platform")
    assert not feed.enabled("emu", "crank-level")
    monkeypatch.setenv("SP2_SHADOW", "yes")
    with pytest.raises(ValueError, match="0 or 1"):
        feed.enabled("emu", "platform")


def test_attach_adds_a_companion_only_when_enabled(monkeypatch, fake_worker):
    live = fake_live()
    monkeypatch.setenv("SP2_SHADOW", "0")
    assert attach.attach(live, "emu", "platform") is None and live.shadow is None and live.companions == []
    monkeypatch.setenv("SP2_SHADOW", "1")
    f = attach.attach(live, "emu", "platform")
    assert f is live.shadow and live.companions == [f]


def test_the_tap_is_on_the_machine_while_on_and_off_costs_nothing(monkeypatch, fake_worker):
    live = fake_live()
    f = feed.ShadowFeed(live)
    f.start()
    assert live.session.machine.tap is f.tap and f.on and fake_worker_of(f).gate.open
    f.set(False)
    assert live.session.machine.tap is None and not f.on and fake_worker_of(f).gate.open is False and f.block() is None
    f.stop()
    assert f.worker is None


def test_one_call_at_a_time_carries_the_records_and_the_facts(monkeypatch, fake_worker):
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


def test_block_is_lost_when_no_answer_for_the_stale_window(monkeypatch, fake_worker):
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


def test_frame_and_hello_carry_the_shadow_or_none(monkeypatch, fake_worker):
    live = fake_live()
    assert realframe._shadow_block(live) is None and realframe._shadow_hello(live) is None
    live.shadow = feed.ShadowFeed(live)
    live.shadow.set(True)
    assert realframe._shadow_hello(live) == {"on": True}
    assert block_of(live.shadow)["state"] == "lost"


def test_the_shadow_verb_is_a_free_row_on_the_machines_and_refused_elsewhere():
    rows = {(v.type, v.action): v for v in verbs.rows() if v.type == "shadow"}
    assert set(rows) == {("shadow", "on"), ("shadow", "off")}
    for v in rows.values():
        assert v.lease == "free" and v.kinds == verbs.MACHINE and v.cli
    assert "shadow" in verbs.with_action()


def test_realcmd_shadow_refuses_without_a_shadow_and_toggles_with_one(monkeypatch, fake_worker):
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


def test_the_sim_refuses_the_verb_with_its_own_words():
    import host.commands as commands

    from host import verbs  # the shadow is the real machine's (12 §3.1): admission refuses it on the sim, before any handler

    row = verbs.find({"type": "shadow", "action": "on"})
    assert row is not None and str(verbs.allowed(row, "sim", verbs.PLATFORM)).startswith("not_on_kind")
    assert "shadow" not in commands.SIM_HANDLERS


# ---- P2.6: the tick-lateness gate (pure) ----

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


def test_the_feed_pauses_its_tap_and_gate_on_lateness_and_says_so(monkeypatch, fake_worker):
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


def test_lateness_is_disarmed_while_the_machine_is_off(monkeypatch, fake_worker):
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
    assert block_of(f)["state"] == "paused" and live.session.machine.tap is None  # on: P2.6 as written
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
