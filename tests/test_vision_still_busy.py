"""host/analysis/geomrec.py still and release: a `cal.vision.still` refused while the hub's own zero check holds the vision thread ("busy (zerocheck)")
is asked again; any other refusal is not (12-05: c1205e stopped at its first hold on it)."""

from __future__ import annotations

import pytest

from host.analysis import geomrec
from host.base.refused import Refused


class _Client:
    def __init__(self, refusals: list[str]):
        self.refusals, self.asks = list(refusals), 0

    def ask(self, msg: dict, timeout: float) -> dict:
        self.asks += 1
        if self.refusals:
            raise Refused(self.refusals.pop(0))
        return {"q": [0.0] * 6, "frames": msg["frames"]}


def test_busy_is_waited_out(monkeypatch):
    monkeypatch.setattr(geomrec.time, "sleep", lambda s: None)
    c = _Client(["busy (zerocheck): wait for it"] * 3)
    assert geomrec.still(c, 24)["frames"] == 24
    assert c.asks == 4


def test_other_refusal_raises(monkeypatch):
    monkeypatch.setattr(geomrec.time, "sleep", lambda s: None)
    c = _Client(["frames 99: 24..48"])
    with pytest.raises(Refused):
        geomrec.still(c, 24)
    assert c.asks == 1


def test_busy_past_the_bound_raises(monkeypatch):
    t = iter(range(0, 10_000, 10))
    monkeypatch.setattr(geomrec.time, "sleep", lambda s: None)
    monkeypatch.setattr(geomrec.time, "monotonic", lambda: float(next(t)))
    c = _Client(["busy (zerocheck): wait for it"] * 1000)
    with pytest.raises(Refused):
        geomrec.still(c, 24)
    assert c.asks < 1000


class _Power:
    def __init__(self, refusals: list[str]):
        self.refusals, self.calls = list(refusals), 0

    def power(self, action: str, timeout: float) -> None:
        self.calls += 1
        if self.refusals:
            raise Refused(self.refusals.pop(0))


def test_a_release_refused_for_a_late_read_is_asked_again(monkeypatch):
    monkeypatch.setattr(geomrec.time, "sleep", lambda s: None)
    c = _Power(["release: legs [2] have not answered a position read for 100 ms: not known to be at rest"] * 2)
    geomrec.release(c)
    assert c.calls == 3


def test_a_release_refused_otherwise_raises_and_the_late_read_gives_up(monkeypatch):
    monkeypatch.setattr(geomrec.time, "sleep", lambda s: None)
    with pytest.raises(Refused):
        geomrec.release(_Power(["release: the platform is moving (stop, let it come to rest)"]))
    c = _Power(["...: not known to be at rest"] * 99)
    with pytest.raises(Refused):
        geomrec.release(c)
    assert c.calls == geomrec.RELEASE_TRIES
