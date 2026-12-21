"""host/cal/zerogate.py kick (#1671): the gate's automatic check ask is backed off, so repeated refusals while no still can verify the
zeros do not ORIGIN in a loop. Only an accepted ask starts the clock: a busy vision thread is re-asked at the next gate."""

from types import SimpleNamespace

import pytest

from host.cal import zerogate
from tests.livestub import live_stub, resting_machine, session_stub


class Vision:
    def __init__(self, busy=False):
        self.asks: list[int] = []
        self.busy = busy

    def check_zeros(self, epoch):
        self.asks.append(epoch)
        if self.busy:
            raise ValueError("vision: busy (measuring): wait for it")


@pytest.fixture
def clock(monkeypatch):
    now = [1000.0]
    monkeypatch.setattr(zerogate, "time", SimpleNamespace(monotonic=lambda: now[0]))
    return now


def _live(vision, doubted: str | None = "legs [0] slipped"):
    return live_stub(
        session=session_stub(machine=resting_machine(zeros_unverified=doubted)),
        vision=vision,
        admitted_epoch=lambda: 7,
    )


def test_the_gate_asks_once_per_backoff(clock):
    v = Vision()
    gate_live = _live(v)
    zerogate.kick(gate_live)
    zerogate.kick(gate_live)
    assert v.asks == [7]  # (the refusal loop does not re-ask inside the backoff)
    clock[0] += zerogate.KICK_BACKOFF_S
    zerogate.kick(gate_live)
    assert v.asks == [7, 7]  # (after the backoff it asks again)


def test_a_busy_thread_is_reasked_at_the_next_gate(clock):
    v = Vision(busy=True)
    gate_live = _live(v)
    zerogate.kick(gate_live)
    zerogate.kick(gate_live)
    assert v.asks == [7, 7]  # (a refused ask starts no clock: the next gate asks again, inside the window)


def test_no_ask_when_the_zeros_are_not_doubted(clock):
    v = Vision()
    zerogate.kick(_live(v, doubted=None))
    assert v.asks == []
