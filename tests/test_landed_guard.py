"""tests/realws.py `home_on` and `landed`: a Move home that is refused fails with the hub's words (#1972), and the wait for the plate is a hang guard,
not a deadline (#570): it passes a slow plate that keeps coming closer, and fails one that stands."""

import asyncio
import json
from types import SimpleNamespace

import aiohttp
import pytest

from host.base.refused import SETPOINT_MOVED
from tests import realws
from tests.livestub import live_stub


def _live():
    return live_stub(session=SimpleNamespace(status=lambda: SimpleNamespace(state="on")), started_by=None)


def _plate(monkeypatch, offsets):
    """The plate's distance from home at each look (deg), the last one repeated."""
    it = iter(offsets)
    cur = [next(it)]

    def home_offset(_s):
        cur[0] = next(it, cur[0])
        return cur[0]

    monkeypatch.setattr(realws, "home_offset", home_offset)
    monkeypatch.setattr(realws, "away", lambda _s: None if cur[0] <= 0.5 else f"{cur[0]:.2f} deg off")


def test_a_slow_plate_that_keeps_coming_closer_lands_past_the_stall_time(monkeypatch):
    monkeypatch.setattr(
        realws, "STALL_S", 0.5
    )  # (looks come every 0.1 s: ten of them do not move it, the plate moves at every one)
    _plate(monkeypatch, [12.0 - 0.2 * k for k in range(60)])
    asyncio.run(realws.landed(_live(), timeout=60.0))


def test_a_plate_that_stands_is_called_stuck_after_the_stall_time(monkeypatch):
    monkeypatch.setattr(realws, "STALL_S", 0.5)
    _plate(monkeypatch, [12.0])
    with pytest.raises(AssertionError, match="stopped coming closer"):
        asyncio.run(realws.landed(_live(), timeout=60.0))


def test_home_fault_reports_the_cause_before_waiting_for_a_stall(monkeypatch):
    _plate(monkeypatch, [12.0])
    live = _live()
    live.session.status = lambda: SimpleNamespace(state="fault", fault="link lost")
    with pytest.raises(AssertionError, match="Move home fault: link lost"):
        asyncio.run(realws.landed(live, timeout=0.0))


class _Page:
    """A page's socket: the hub's answers, one for each command sent on it; `heard`: what it had to say before."""

    def __init__(self, *answers: dict, heard: tuple[dict, ...] = ()):
        self.answers, self.sent = list(answers), []
        self.q: asyncio.Queue[SimpleNamespace] = asyncio.Queue()
        for m in heard:
            self._say(m)

    def _say(self, m: dict) -> None:
        self.q.put_nowait(SimpleNamespace(type=aiohttp.WSMsgType.TEXT, data=json.dumps(m)))

    async def send_str(self, text: str) -> None:
        self.sent.append(json.loads(text)["type"])
        self._say(self.answers.pop(0))

    async def receive(self):
        return await self.q.get()


PLANNED = {"type": "planned", "T": 1.0}


def _refused(message: str, code: str | None = None, re: str = "move") -> dict:
    return {"type": "refused", "re": re, "message": message, "code": code}


def _move_home(monkeypatch, page: _Page, offsets) -> list[str]:
    """`home_on` through this page: the commands it sent."""
    monkeypatch.setattr(realws, "STALL_S", 0.5)
    _plate(monkeypatch, offsets)
    live = _live()
    live.session.ready = lambda: [SimpleNamespace(home=[0.0] * 6)]
    asyncio.run(realws.home_on(page, live, timeout=60.0))
    return page.sent


def test_a_refused_move_home_fails_with_the_hubs_words(monkeypatch):
    page = _Page(_refused("move: a zero is doubted: Check zeros first", "zeros_unverified"))
    with pytest.raises(AssertionError, match=r"refused \(zeros_unverified\): move: a zero is doubted"):
        _move_home(monkeypatch, page, [12.0])


def test_a_move_home_refused_for_the_moment_is_asked_again(monkeypatch):
    moment = _refused("move: the setpoint moved while it was certified", SETPOINT_MOVED)
    assert _move_home(monkeypatch, _Page(moment, PLANNED), [12.0, 0.0]) == ["move", "move"]
    monkeypatch.setattr(realws, "ASK_S", 0.0)
    with pytest.raises(AssertionError, match="the setpoint moved while it was certified"):
        _move_home(monkeypatch, _Page(moment, PLANNED), [12.0])


def test_the_refusal_of_an_earlier_command_is_not_the_move_homes(monkeypatch):
    earlier = _refused("enable: the platform is moving", re="power")
    assert _move_home(monkeypatch, _Page(PLANNED, heard=(earlier,)), [12.0, 0.0]) == ["move"]
