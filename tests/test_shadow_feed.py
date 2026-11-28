"""The shadow's live feed without a plant (host/shadow/feed.py, attach.py; docs/unify-plan/05 P2.4c): the switch (SP2_SHADOW, never on
the sim or the crank-level rig), the tap on the machine when it is on and off when it is not, one call at a time with the records and
the facts, the block's staleness, the verbs and their refusals. The child is a fake here; the emu acceptance is tests/test_shadow_emu.py."""

import time
from concurrent.futures import Future
from types import SimpleNamespace

import pytest

from host import realcmd, realframe, verbs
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

    src = open(commands.__file__).read()
    assert '"the sim has no shadow"' in src  # the branch exists; the sim's dispatch test is tests/test_sim_commands.py's job
