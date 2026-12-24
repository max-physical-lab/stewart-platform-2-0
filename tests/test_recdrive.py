"""host/analysis/recdrive.py go, still and release: a move is over when the client says the plate arrived, and one that ended short stops the
recorder; a `cal.vision.still` refused while the hub's own zero check holds the vision thread ("busy (zerocheck)")
is asked again; any other refusal is not (12-05: c1205e stopped at its first hold on it)."""

from __future__ import annotations

import json
from unittest.mock import MagicMock

import pytest

from host.analysis import recdrive
from host.base.refused import SETPOINT_MOVED, Refused
from host.served import reallive

from tests.livestub import double_live


class _Client:
    def __init__(self, refusals: list[str]):
        self.refusals, self.asks = list(refusals), 0

    def ask(self, msg: dict, timeout: float) -> dict:
        self.asks += 1
        if self.refusals:
            raise Refused(self.refusals.pop(0))
        return {"q": [0.0] * 6, "frames": msg["frames"]}


def test_busy_is_waited_out(monkeypatch):
    monkeypatch.setattr(recdrive.time, "sleep", lambda s: None)
    c = _Client(["busy (zerocheck): wait for it"] * 3)
    assert recdrive.still(c, 24)["frames"] == 24
    assert c.asks == 4


def test_other_refusal_raises(monkeypatch):
    monkeypatch.setattr(recdrive.time, "sleep", lambda s: None)
    c = _Client(["frames 99: 24..48"])
    with pytest.raises(Refused):
        recdrive.still(c, 24)
    assert c.asks == 1


def test_busy_past_the_bound_raises(monkeypatch):
    t = iter(range(0, 10_000, 10))
    monkeypatch.setattr(recdrive.time, "sleep", lambda s: None)
    monkeypatch.setattr(recdrive.time, "monotonic", lambda: float(next(t)))
    c = _Client(["busy (zerocheck): wait for it"] * 1000)
    with pytest.raises(Refused):
        recdrive.still(c, 24)
    assert c.asks < 1000


class _Power:
    def __init__(self, refusals: list[str]):
        self.refusals, self.calls = list(refusals), 0

    def power(self, action: str, timeout: float) -> None:
        self.calls += 1
        if self.refusals:
            raise Refused(self.refusals.pop(0))


def test_a_release_refused_for_a_late_read_is_asked_again(monkeypatch):
    monkeypatch.setattr(recdrive.time, "sleep", lambda s: None)
    c = _Power(["release: legs [2] have not answered a position read for 100 ms: not known to be at rest"] * 2)
    recdrive.release(c)
    assert c.calls == 3


def test_a_release_refused_otherwise_raises_and_the_late_read_gives_up(monkeypatch):
    monkeypatch.setattr(recdrive.time, "sleep", lambda s: None)
    with pytest.raises(Refused):
        recdrive.release(_Power(["release: the platform is moving (stop, let it come to rest)"]))
    c = _Power(["...: not known to be at rest"] * 99)
    with pytest.raises(Refused):
        recdrive.release(c)
    assert c.calls == recdrive.RELEASE_TRIES


class _Mover:
    def __init__(self, outcome: str, refusals: tuple[Refused, ...] = ()):
        self.outcome, self.refusals, self.moves = outcome, list(refusals), 0

    def move(self, target: list, speed: float) -> dict:
        self.moves += 1
        if self.refusals:
            raise self.refusals.pop(0)
        return {"T": 1.0}

    def finish_move(self, plan: dict, target: list) -> dict:
        return {"outcome": self.outcome, "why": "fault: leg 3 stalled"}


MOVED = Refused("not run: the machine moved while it was certified", re="move", code=SETPOINT_MOVED)


def _as_the_client_hears_it(monkeypatch, refusal: Exception) -> Refused:
    """The refusal of a move by the hub, sent to its page and read by the client (host/client/api.py)."""
    said: list[dict] = []
    monkeypatch.setattr(reallive.realcmd, "run", MagicMock(side_effect=refusal))
    double_live(said.append).run_command(1, {"type": "move", "target": [0.0] * 6})
    [r] = said
    return Refused(r["message"], re=r["re"], code=r.get("code"))


def test_a_move_the_hub_refused_for_its_setpoint_is_asked_again_whatever_the_words(monkeypatch):
    monkeypatch.setattr(recdrive.time, "sleep", lambda s: None)
    c = _Mover("done", (_as_the_client_hears_it(monkeypatch, Refused("in any words", code=SETPOINT_MOVED)),))
    recdrive.go(c, [0.0] * 6)
    assert c.moves == 2


def test_a_move_a_stop_ended_is_not_asked_again(monkeypatch):
    """Nothing moves by itself after a Stop: the recorder ends with the Stop's words."""
    c = _Mover(
        "done", (_as_the_client_hears_it(monkeypatch, ValueError("not run: a Stop came while it was certified")),)
    )
    with pytest.raises(Refused, match="a Stop came"):
        recdrive.go(c, [0.0] * 6)
    assert c.moves == 1


def test_a_move_refused_for_the_moment_is_asked_again_and_ends_at_the_pose(monkeypatch):
    monkeypatch.setattr(recdrive.time, "sleep", lambda s: None)
    c = _Mover("done", (MOVED,))
    recdrive.go(c, [0.0] * 6)
    assert c.moves == 2


def test_a_move_that_ends_short_stops_the_recorder():
    with pytest.raises(RuntimeError, match="leg 3 stalled"):
        recdrive.go(_Mover("short"), [1.0] * 6)


def test_each_retry_is_said_once_with_its_refusal_and_try_count(monkeypatch):
    monkeypatch.setattr(recdrive.time, "sleep", lambda s: None)
    said: list[str] = []
    recdrive.go(_Mover("done", (MOVED,) * 2), [0.0] * 6, log=said.append)
    assert [json.loads(line)["try"] for line in said] == [1, 2]
    assert all("while it was certified" in line for line in said)
    said.clear()
    recdrive.still(_Client(["busy (zerocheck): wait for it"] * 2), 24, log=said.append)
    assert [json.loads(line)["try"] for line in said] == [1, 2]
    assert all("busy (zerocheck)" in line for line in said)
    said.clear()
    recdrive.release(_Power(["release: legs [2] not known to be at rest"] * 2), log=said.append)
    assert [json.loads(line)["try"] for line in said] == [1, 2]
    assert all("not known to be at rest" in line for line in said)


def test_a_retry_surfaces_on_stderr_when_no_log_is_given(monkeypatch, capsys):
    monkeypatch.setattr(recdrive.time, "sleep", lambda s: None)
    recdrive.go(_Mover("done", (MOVED,)), [0.0] * 6)
    assert "while it was certified" in capsys.readouterr().err


class _Frame:
    def __init__(self, frame: dict):
        self._frame = frame

    def frame(self, fresh: bool) -> dict:
        return self._frame


def test_state_is_none_when_the_frame_has_no_power_state():
    assert recdrive.state(_Frame({})) is None
    assert recdrive.state(_Frame({"host": {}})) is None
    assert recdrive.state(_Frame({"host": {"power": {}}})) is None
    assert recdrive.state(_Frame({"host": {"power": {"state": "on"}}})) == "on"
