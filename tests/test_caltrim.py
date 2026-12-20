"""host/calrun/caltrim.py: the platform rig's trim is an increment taken in any state (user 11-30) — during a move it moves that leg by the trim
on top of whatever the mode sends; increments add up in memory, and the file takes the running zero (whatever other writer came between,
and never stacked on a pending trim no session ran); beyond MAX_ZERO the file holds it in trim_pending; without a file the trim is the
session's."""

import json

import numpy as np
import pytest

from host.cal import calib
from host.calrun import caltrim
from host.link import calmodel
from host.cal.calstore import CalStore
from host.emu.cmachine import CMachine
from host.session.host import Follow, Host
from host.session.runner import Runner
from space.scene import ASSETS
from tests.calfixtures import write_cal_file
from tests.livestub import live_stub, resting_machine, session_stub
from tests.rtstub import rt_machine

GOOD = {
    "version": 1,
    "legmap": [1, 2, 3, 4, 5, 6],
    "sign": [1, -1, 1, -1, 1, -1],
    "turns": [0, 0, 0, 0, 0, 0],
    "zero": [0.0] * 6,
    "current_ma": [1000] * 6,
    "meta": {"by": "test"},
}


@pytest.fixture
def cal_file(tmp_path, monkeypatch):
    return write_cal_file(tmp_path, monkeypatch, GOOD)


class _Log:
    """The session's event log (host/base/eventlog.py `add`): a failed save is written here as trim_not_saved."""

    def __init__(self):
        self.events = []

    def add(self, kind, **kw):
        self.events.append((kind, kw))


def session(cal):
    rig = json.loads((ASSETS / "rig.json").read_text())
    return session_stub(host=Host(rig, 800.0), calib=cal, machine=resting_machine(), geom=None, log=_Log())


def live_of(s):
    """A served live: the session and its Stop admission (RealLive.stops, a stub from tests.livestub)."""
    from tests.livestub import stops_for

    live = live_stub(session=s, vision=None)
    live.stops = stops_for(live)
    return live


def test_increments_add_up_in_memory_and_in_the_file_whatever_came_between(cal_file):
    s = session(calib.load(cal_file))
    live = live_of(s)
    caltrim.trim(live, 2, 0.5)
    caltrim.trim(live, 2, 0.25)
    caltrim.flush()
    CalStore(cal_file, fullsync=False).update(
        "host:current", "another writer", lambda d: d.update(current_ma=[900] * 6)
    )
    caltrim.trim(live, 4, -0.1)
    caltrim.flush()
    want = np.radians([0, 0, -0.75, 0, 0.1, 0])
    np.testing.assert_allclose(s.host.cal, want, atol=1e-12)
    doc = json.loads(cal_file.read_text())
    np.testing.assert_allclose(doc["zero"], want, atol=1e-12)
    assert doc["current_ma"] == [900] * 6 and s.calib.rev == doc["rev"]


def test_a_caltrim_increment_voided_by_a_stop_changes_neither_memory_nor_file(cal_file):
    """caltrim.trim's check runs under the runner's lock before the zero changes: a voided increment moves nothing."""
    s = session(calib.load(cal_file))
    before_mem = None if s.host.cal is None else np.array(s.host.cal, float)
    before_file = json.loads(cal_file.read_text())["zero"]
    live = live_of(s)
    epoch = live.stops.admitted_epoch(None)  # the increment's command, admitted before the Stop
    live.stops.admit("stop", "stop", True, {"type": "power", "action": "stop"}, frozenset())  # a Stop came since
    live.stops.give_token()

    try:
        caltrim.trim(live, 2, 0.5, epoch=epoch)
    except ValueError:
        pass
    caltrim.flush()
    now_mem = None if s.host.cal is None else np.array(s.host.cal, float)
    assert (before_mem is None and now_mem is None) or (
        before_mem is not None and now_mem is not None and np.array_equal(now_mem, before_mem)
    ), "a voided increment changed the running zero"
    assert json.loads(cal_file.read_text())["zero"] == before_file, "a voided increment reached the file"


def test_correcting_a_whole_turn_does_not_allow_trim_before_home_verification(cal_file):
    s = session(calib.load(cal_file))
    s.machine = rt_machine(s.calib)
    s.machine.zeros_unverified = "camera correction away from Home"
    s.machine.turns_proven = True
    before = s.host.cal
    before_file = cal_file.read_bytes()
    with pytest.raises(ValueError, match="finish camera calibration at Home"):
        caltrim.trim(live_of(s), 2, 0.5)
    caltrim.flush()
    assert s.host.cal is before and cal_file.read_bytes() == before_file


def test_beyond_max_zero_the_file_keeps_its_zero_and_the_trims_wait_in_trim_pending(cal_file):
    s = session(calib.load(cal_file))
    live = live_of(s)
    for _ in range(6):
        caltrim.trim(live, 0, -2.0)  # 12° > MAX_ZERO (11.5°)
    caltrim.flush()
    doc = json.loads(cal_file.read_text())
    assert abs(doc["zero"][0]) <= calmodel.MAX_ZERO and doc["trim_pending"]["legs"] == [
        0
    ]  # (its last zero in range, as the writes saw it)
    assert doc["trim_pending"]["zero"][0] == pytest.approx(np.radians(12.0))


def test_a_pending_trim_from_before_a_restart_is_not_stacked_on(cal_file):
    """The real machine 11-30: a −18° trim went to trim_pending, the hub restarted (it runs the file's zero, only reporting the pending
    one), Follow trimmed −18° again: the file must hold the running −18°, not −36°."""
    CalStore(cal_file, fullsync=False).update(
        "host:trim",
        "an earlier session's",
        lambda d: d.update(
            trim_pending={"zero": [np.radians(18.0)] + [0.0] * 5, "legs": [0], "at": "x", "base_rev": 1}
        ),
    )
    s = session(calib.load(cal_file))  # (a restart: the file's zero, 0)
    caltrim.trim(live_of(s), 0, -18.0)
    caltrim.flush()
    doc = json.loads(cal_file.read_text())
    assert doc["trim_pending"]["zero"][0] == pytest.approx(np.radians(18.0)) and s.calib.zero[0] == pytest.approx(
        np.radians(18.0)
    )


def test_without_a_file_the_trim_is_the_sessions():
    s = session(calmodel.Calib((1, 2, 3, 4, 5, 6), (1,) * 6, (0,) * 6, (0.0,) * 6))  # (rev None: the emulator's)
    msg = caltrim.trim(live_of(s), 1, 0.3)
    assert "this session only" in msg and s.host.cal[1] == pytest.approx(-np.radians(0.3))


def _move(trim_at: float | None) -> np.ndarray:
    """A 10° yaw sweep on the C machine; a +0.5° trim of leg 3 pressed `trim_at` s into it: the cranks 0.3 s after the sweep's end."""
    m = CMachine(None, seed=5)
    host = Host(m.plant.rig, 800.0)
    m.calibrate_host(host)
    run = Runner(host, m)
    run.advance(
        m.plant.t + 4.0
    )  # (the fixture's supply is on at the boot; its drives take 3.1-3.3 s to power up, #576)
    s = session_stub(host=host, calib=calmodel.Calib((1, 2, 3, 4, 5, 6), (1,) * 6, (0,) * 6, (0.0,) * 6))
    host.mode = Follow(lambda t: [0, 0, 0, 0, 0, 10 * np.sin(np.pi * min(t, 1.0))], 1.0)
    t0 = m.plant.t
    if trim_at is not None:
        run.advance(t0 + trim_at)
        caltrim.trim(live_of(s), 3, 0.5)
    run.advance(t0 + 1.3)
    return np.degrees(m.plant.cranks()[0] - m.plant.q0)


def test_a_trim_pressed_mid_move_moves_that_leg_by_it_and_no_other():
    plain, trimmed = _move(None), _move(0.4)
    d = trimmed - plain
    assert d[3] == pytest.approx(0.5, abs=0.02)  # (the hold's own sag differs by a hair at another crank angle)
    assert np.abs(np.delete(d, 3)).max() < 0.02
