"""#907: the last-pose file must hold the pose the drives stand at when the supply is cut.

The bench (REAL 2026-12-13): `power release` at home wrote home; the plate sagged (z 32.5 -> 21 mm) over ~1 s; the supply went off 1.2 s later,
before the 2 s write period came round, so the file kept home and the re-powered G474 read the legs a whole turn off (fault, ambiguous).
Two writes close that: the reads are written at the supply's cut (`write_now`, before `power motor off`), and once the reads come to rest after
a stop (a sag ends in a pose the file must hold, not the one the stop caught).
"""

from __future__ import annotations

import math
from types import SimpleNamespace
from typing import Any, cast

from host.safety import continuity as c
from host.safety.lastpose import HOUSEKEEP, Keeper
from host.session import powerverb
from tests.livestub import session_stub

HOME = [0.3, 0.1, -0.2, 0.0, 0.4, -0.1]


class _Clock:
    t = 0.0

    def now(self) -> float:
        return self.t


def _stub(clock: _Clock) -> Any:
    m = SimpleNamespace(
        clock=clock, q=list(HOME), state="on", qok=0x3F, lost=None, rx=0.0, hold_enable=None, jumps=0, calib=SimpleNamespace(sign=[1] * 6, turns=[0] * 6, rev=0)
    )
    m.status = lambda: SimpleNamespace(state=m.state, q=list(m.q))
    return cast(Any, m)


def _file_q(path: str, k: Keeper) -> list[float]:
    lp = c.read_last_pose(path, k.frame())
    assert lp is not None
    return list(lp.q)


def _released(tmp_path) -> tuple[_Clock, Any, Keeper, str]:
    """A keeper on, then released at t=0.2 (the stop's write: home). The sag is the caller's."""
    clock = _Clock()
    m = _stub(clock)
    path = str(tmp_path / "last_pose.json")
    k = Keeper(m, path)
    c.seed_last_pose(path, HOME, k.frame(), 1, 0.0, qok=0x3F)
    clock.t = m.rx = 0.1
    k.housekeep()  # on: the trail starts
    m.state = "stopped"
    clock.t = m.rx = 0.2
    k.housekeep()  # the release: the stop's write, home
    assert _file_q(path, k) == HOME
    return clock, m, k, path


def _sag(m: Any, t: float) -> None:
    """The plate sags 6 deg on leg 0 over 0.8 s from the release at 0.2 s, then stays there."""
    m.q[0] = HOME[0] - math.radians(6.0) * min(1.0, max(0.0, (t - 0.2) / 0.8))


def test_the_reads_are_written_when_they_come_to_rest_after_a_release(tmp_path):
    """The sag ends at 1.0 s. The file must hold the settled pose by 1.9 s, before the 2 s period would write it: without the settle write it still
    holds home then (the bench's fault)."""
    clock, m, k, path = _released(tmp_path)
    for i in range(3, 20):  # 0.3 s .. 1.9 s at the housekeeping rate
        clock.t = m.rx = i * HOUSEKEEP
        _sag(m, clock.t)
        k.housekeep()
    assert abs(_file_q(path, k)[0] - m.q[0]) < math.radians(0.05)


def test_write_now_writes_the_reads_the_drives_stand_at(tmp_path):
    """Mid-sag, at the supply's cut: the file takes the reads as they are now, not the last periodic write (home)."""
    clock, m, k, path = _released(tmp_path)
    clock.t = m.rx = 0.5
    _sag(m, clock.t)  # still falling
    assert k.write_now() is True
    assert abs(_file_q(path, k)[0] - m.q[0]) < math.radians(0.05)


def test_motor_off_writes_the_reference_before_the_cut(monkeypatch):
    order: list[str] = []
    s = session_stub(
        machine=SimpleNamespace(motor_power=lambda level: order.append("cut") or level),
        keeper=SimpleNamespace(write_now=lambda: order.append("write")),
    )
    live = SimpleNamespace(session=s, lease=SimpleNamespace(holder="test"), hold=lambda: None)
    monkeypatch.setattr(powerverb.mpwr, "state", lambda level: level)
    powerverb.motor(live, {"state": "off"})
    assert order == ["write", "cut"]
