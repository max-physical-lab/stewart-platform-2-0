"""`calrun.recalibrate` (host/served/recalibrate.py): the zeros' whole recovery from the park pose to holding at home, and every way it can end. The
job's own flow on a simulated machine (World); the last test runs it through the hub on the emulated one, with only the camera stood in for."""

from __future__ import annotations

from hwc.serve.control.work import Work
from host.session.holding import HOLDS as holding
from hwc.serve.control import holdrecord
from hwc.serve.control import lease as leases
from hwc.serve.control import bench as benchctl
from host.session.holding import HOLDS
import asyncio
import json
import threading
import time
from pathlib import Path
from types import SimpleNamespace
from typing import Any, cast

import numpy as np
import pytest

from host.base import rigdata
from hwc.motor.fwcfg import const
from host.base.machines import QOK_ALL
from hwc.motor.linkvocab import MOVING
from host.base.refused import HOST_STALLED, LOOK_STALE
from hwc.serve.refused import CAL_LATE
from hwc.serve.refused import Reason, Refused, refused_for
from host.contract.verbtable import VERBS as verbs
from hwc.motor.conn import RtRpcRefused
from host.rules import zeros
from host.served import jobs, realmove, recalibrate, recallevel, recalwait, realrecord, realscripts
from host.served.recalwait import Wait

from space.scene import home_pose
from tests.livestub import LeaseStub, host_stub, live_stub, resting_machine, session_stub
from tests.realws import claimed_ws, emu_server, fresh, frame_where, next_msg, pumping, run, until
from tests.waiting import wait_until

HOME, PARK = home_pose(), np.array(rigdata.PARK_POSE)
DOUBT = zeros.Zeros(zeros.DOUBTED, reason="slipped", legs=(2,)).refusal()
PAGE = 7


class Camera:
    """The vision verbs' surface the job uses: `looks` says how each calibration ends, in order (the last one repeats)."""

    emulated = False

    def __init__(self, world, looks):
        self.world, self.looks, self.calls = world, list(looks), 0
        self.busy, self.result, self.check, self.error = False, None, None, None

    def calibrate(self, who, client, epoch=None):
        look = self.looks[min(self.calls, len(self.looks) - 1)]
        self.calls += 1
        self.result, self.check = look(self.world, self.world.machine)

    def snapshot(self):
        return {"stream": {"error": self.error}}


def turns(world, m):
    """A look away from home: the whole turns proven, the fraction not."""
    m.zeros_unverified, m.turns_proof.proven = DOUBT, True
    return {"ok": True, "near": False}, {"ok": True}


def coarse(world, m):
    """A look at home whose own read said it was not there: written, still to be looked at again."""
    return turns(world, m)


def trusted(world, m):
    near = bool(np.allclose(world.pose, HOME, atol=1.0))
    m.zeros_unverified, m.turns_proof.proven = (None, False) if near else (DOUBT, True)
    return {"ok": True, "near": near}, {"ok": True}


def blind(world, m):
    return {"ok": False, "msg": "the board is not in view"}, None


class World:
    """A machine at the park pose with its zeros doubted, drives off."""

    def __init__(self, monkeypatch, looks=(turns, trusted), state="off", pose=PARK, fault_code=None):
        self.pose, self.state, self.fault_code = np.array(pose), state, fault_code
        self.moves: list[Any] = []
        self.boots, self.answers = 0, True  # answers: a silent leg comes back when booted
        self.back: tuple[int, ...] | None = None  # the drives the G474 reports (None: a G474 without the heartbeat)
        self.powers: list[str] = []
        self.says: list[str] = []  # the states the board tells next, one a read, before `state` holds
        self.fault: str | None = None
        self.reenable: str | None = None  # the next Enable switches a leg off and on, and ends in this state
        self.settling, self.unsettled = 0, "moving"  # Enables refused for now, and the refusal's code
        self.refuse_starts: list[str] = []  # move starts refused for now, with their codes
        self.refused_starts = 0
        self.move_ends = lambda go: self.arrive()
        self.outcome: str | None = None  # how a move's record says it ended (None: as the pose shows)
        world = self
        machine = resting_machine(
            status=self._status,
            qok=QOK_ALL,
            power=self._power,
            motor_supply=lambda: "on",
            zeros_unverified=DOUBT,
            turns_proof=SimpleNamespace(proven=False, epoch=0, prove=lambda p, e: None, end=lambda: None),
        )
        self.machine = machine
        host = host_stub(mode=None, lost=None, measured=lambda: world.pose)
        self.session = session_stub(machine=machine, host=host, calib=SimpleNamespace(zero=np.zeros(6)))
        self.session.ready = lambda: (SimpleNamespace(home=HOME),)
        self.session.require_on = lambda settle=False: None
        self.session.drive_power = self._power
        self.session.reprobe = self._reprobe
        stops: Any = SimpleNamespace(epoch=3)
        self.taken: list[int] = []
        idle = SimpleNamespace(taken=self.taken.append, moved=None)
        self.live = live_stub(session=self.session, stops=stops, idle=idle, lease=LeaseStub(holder=PAGE))
        self.work = leases.begin(self.live, Work(stops, page=PAGE, hold="h1"))  # the command's (admission.stamp)
        self.live.hold = self._hold
        self.live.vision = Camera(self, looks)
        monkeypatch.setattr(recalibrate.benchctl, "holder", lambda live: None)
        monkeypatch.setattr(recalibrate.powering, "energize_locked", self._energize)
        monkeypatch.setattr(recalibrate.realmove, "start", self._start)
        monkeypatch.setattr(self.live.jobs, "record", self._record)
        monkeypatch.setattr(recalibrate, "LOOK_S", 5.0)
        monkeypatch.setattr(recalibrate, "POWER_S", 1.0)
        self.job = self.live.recal

    def _status(self):
        self.told = self.says.pop(0) if self.says else self.state
        return SimpleNamespace(state=self.told, back=self.back, fault=self.fault)

    def _power(self, action, *_, **_k):
        assert action != "stop" or self.told not in ("enabling", "clearing"), "a Stop into an Enable"
        self.powers.append(action)
        self.state = "off" if action == "release" else "stopped"

    def _energize(self, live, action, leg, work, by=None):
        if self.settling > 0:
            self.settling -= 1
            raise Refused("not now", code=self.unsettled)
        if self.fault_code is not None and action == "enable":
            code, self.fault_code = self.fault_code, None
            raise Refused("a drive tripped", code=code)
        self.powers.append(action)
        self.state = "off" if action == "clear" else "on"
        if action == "enable" and self.reenable:
            self.says = ["fault", *["enabling"] * 3]
            self.reenable, self.state = None, self.reenable

    def _reprobe(self):
        assert self.state == "off"
        self.boots += 1
        if self.answers:
            self.machine.qok = QOK_ALL
        return [2]

    def _hold(self, *_a, **_k):
        self.session.host.mode = None

    def _start(self, live, page, msg):
        if self.refuse_starts:
            self.refused_starts += 1
            raise Refused("move: refused for now", code=self.refuse_starts.pop(0))
        assert self.state == "on" and live.work is self.work
        go = realmove.Go(SimpleNamespace(T=1.0))
        self.moves.append((page, msg["target"]))
        self.session.host.mode = go
        self.move_ends(go)
        return f"boot-{len(self.moves)}"

    def _record(self, job):
        assert job == f"boot-{len(self.moves)}"
        return {"status": "ended", "outcome": self.outcome or ("done" if np.allclose(self.pose, HOME) else "short")}

    def arrive(self):
        self.pose, self.session.host.mode = HOME.copy(), None

    def start(self) -> None:
        self.job.start(PAGE, ("me", "page"), self.work)

    def run(self) -> dict:
        self.start()
        return self.end()

    def end(self) -> dict:
        limit = time.monotonic() + 20.0
        while self.job.running:
            assert time.monotonic() < limit, "the job did not end"
            time.sleep(0.01)
        assert self.job.result is not None
        return self.job.result


def until_step(world, step):
    limit = time.monotonic() + 10.0
    while world.job.step != step or (step == "home" and not world.moves):
        assert time.monotonic() < limit and world.job.running
        time.sleep(0.005)


def _level_world(
    monkeypatch,
    tmp_path,
    *,
    fit_out=None,
    stale=False,
    section=True,
    simulated=True,
    over=True,
    off_path=False,
    swap_rec=False,
    state_after=None,
    end_in_fit=False,
    start_refusals=(),
):
    """The job at home trusted, its level step played on a stub ScriptRun (its start installs it and ends it at once) over an
    explicit session recording, the fit (prepfit) and the store (a real calibration file) at their seams; the level fitted
    through is radians([0.02, 0.03])."""
    from core.rig import rig_of
    from host.cal import prepfit
    from host.cal.calstore import CalStore
    from host.session.posehold import waypoints
    from host.session.scriptrun import AtHome, ScriptRun
    from tests.calfixtures import write_cal_file

    w = World(monkeypatch, looks=(trusted,), pose=HOME)
    w.session.ready = lambda: (SimpleNamespace(home=HOME, rig=rig_of()),)
    path = write_cal_file(tmp_path, monkeypatch)
    w.session.calib_path = path
    store = CalStore(path)
    if section:
        sec = {
            "A": np.eye(3).tolist(),
            "gyro": {"k": [1.0, 1.0, 1.0], "bias_rad_s": [0.0, 0.0, 0.0], "tau_s": 0.0},
            "accel": {"k": [1.0, 1.0, 1.0], "bias_g": [0.0, 0.0, 0.0]},
            "level_rad": [0.02, 0.03],
            "r_mm": [0.0, 0.0, 0.0],
        }
        store.update("ident:imu", "test section", lambda d: d.__setitem__("imu", sec))
    if stale:
        store.update("host:rezero", "zero", lambda d: d.__setitem__("zero", [0.11, -0.02, 0.0, 0.003, 0.0, -0.1]))
    taken = SimpleNamespace(between=lambda a, b: taken)
    srec = SimpleNamespace(
        name="level-sess",
        meta={"machine": "emu"},
        simulated=lambda: simulated,
        snapshot=lambda: (taken, None, []),
        kept=lambda: (taken, None, []),
    )
    w.live.recs.session_rec = srec
    mode = ScriptRun(
        "prep-level",
        AtHome(HOME),
        0.0,
        script=waypoints(
            prepfit.POSES,
            [prepfit.MOVE_S] * len(prepfit.POSES),
            [prepfit.DWELL_S] * len(prepfit.POSES),
        ),
    )
    mode.progress.prog = mode.progress.duration if over else mode.progress.duration / 2
    if off_path:
        mode.followed.since, mode.followed.worst = 1.0, 5.0
    starts, refusals = [], list(start_refusals)

    def fake_start(live, page, loaded, rec):
        starts.append(rec)
        if refusals:
            raise refused_for("script", Reason("the gate says no, for now", refusals.pop(0)))
        if swap_rec:
            live.recs.session_rec = None
        if state_after is not None:
            w.state = state_after
        w.session.host.mode = mode
        threading.Timer(0.25, lambda: setattr(w.session.host, "mode", None)).start()

    def fake_fit(*_a, **_k):
        if end_in_fit:
            w.job.cancel("test stop")
        return fit_out

    monkeypatch.setattr(realscripts, "start", fake_start)
    monkeypatch.setattr(prepfit, "stills", lambda *a, **k: {"why": []})
    monkeypatch.setattr(prepfit, "fit", fake_fit)
    return w, store, starts


_PASSING_FIT = {
    "level_deg": [0.4, -0.3],
    "level_sd_deg": [0.05, 0.05],
    "k": [1.0, 1.0, 1.0],
    "bias_g": [0.0, 0.0, 0.0],
    "why": [],
    "slipped": False,
}
_STORED_LEVEL = [0.02, 0.03]  # rad, as seeded in _level_world


def test_the_level_step_stores_a_passing_fit_over_the_session_recording(monkeypatch, tmp_path):
    w, store, starts = _level_world(monkeypatch, tmp_path, fit_out=dict(_PASSING_FIT))
    got = w.run()
    assert got["ok"] and "level +0.40° -0.30°" in got["why"], got
    assert starts == [None]  # (the open session recording taps the motion: no recording of its own)
    assert np.allclose(store.read()["imu"]["level_rad"], np.radians([0.4, -0.3]))


@pytest.mark.parametrize(
    ("fit_out", "code", "why"),
    [
        (
            {
                "slipped": True,
                "why": ["a move's turn, gyro against encoders, 2.40° (> 1°): motor 3 slipped (+5.0° of crank)"],
            },
            "slipped",
            "motor 3 slipped",
        ),
        (
            {"slipped": False, "why": ["a still's tilt, IMU against encoders: 1.40° (> 1°)"]},
            "level",
            "a still's tilt",
        ),
    ],
)
def test_a_refused_level_fit_ends_the_job_and_stores_nothing(monkeypatch, tmp_path, fit_out, code, why):
    w, store, _starts = _level_world(monkeypatch, tmp_path, fit_out=fit_out)
    got = w.run()
    assert got["code"] == code and why in got["why"], got
    assert np.allclose(store.read()["imu"]["level_rad"], _STORED_LEVEL)


@pytest.mark.parametrize(
    ("kw", "why"),
    [
        ({"over": False}, "before its end"),
        ({"off_path": True}, "off its path"),
        ({"swap_rec": True}, "its session recording ended"),
        ({"state_after": "fault"}, "the machine is fault"),
    ],
)
def test_a_level_motion_that_did_not_run_to_done_stores_nothing(monkeypatch, tmp_path, kw, why):
    w, store, _starts = _level_world(monkeypatch, tmp_path, fit_out=dict(_PASSING_FIT), **kw)
    got = w.run()
    assert got["code"] == "failed" and why in got["why"], got
    assert np.allclose(store.read()["imu"]["level_rad"], _STORED_LEVEL)


def test_a_job_ended_during_the_level_fit_stores_nothing(monkeypatch, tmp_path):
    w, store, _starts = _level_world(monkeypatch, tmp_path, fit_out=dict(_PASSING_FIT), end_in_fit=True)
    got = w.run()
    assert got["code"] == "stopped", got
    assert np.allclose(store.read()["imu"]["level_rad"], _STORED_LEVEL)


@pytest.mark.parametrize(
    ("kw", "ok", "why"),
    [
        ({"stale": True, "simulated": False}, False, "the IMU ranges were never heard"),
        ({"stale": False, "simulated": False}, True, "the IMU ranges were never heard"),
        ({"section": False}, True, "the store has no IMU section"),
    ],
)
def test_level_not_measured_against_a_stale_stored_level_ends_level(monkeypatch, tmp_path, kw, ok, why):
    """Not measured with the stored level stale: `level`, saying both (again would change nothing); still standing (or
    none stored): done, with the why."""
    w, store, _starts = _level_world(monkeypatch, tmp_path, fit_out=dict(_PASSING_FIT), **kw)
    got = w.run()
    assert got["ok"] is ok and why in got["why"], got
    if ok:
        assert "level not measured: " in got["why"], got
    else:
        assert got["code"] == "level" and "older than the zeros" in got["why"], got
    if kw.get("section", True):
        assert np.allclose(store.read()["imu"]["level_rad"], _STORED_LEVEL)


def test_the_level_motion_is_asked_again_for_a_passing_refusal(monkeypatch, tmp_path):
    w, _store, starts = _level_world(
        monkeypatch, tmp_path, fit_out=dict(_PASSING_FIT), start_refusals=[HOST_STALLED, CAL_LATE]
    )
    got = w.run()
    assert got["ok"] and len(starts) == 3, got


@pytest.mark.parametrize("code", [LOOK_STALE, HOST_STALLED, CAL_LATE])
def test_a_script_start_refuses_with_the_gates_code(monkeypatch, code):
    """The gate's coded reason reaches the caller as its code (host/served/realscripts.py), so a passer-by (`_again`) can ask again."""
    from host.cal import zerogate
    from tests.livestub import host_stub, live_stub, session_stub

    live = live_stub(session=session_stub(host=host_stub(mode=None, lost=None)))
    live.session.require_on = lambda **_k: None
    live.stops = SimpleNamespace(epoch=3)
    monkeypatch.setattr(zerogate, "drive_gate", lambda _live: Reason("the gate says no", code))
    loaded = SimpleNamespace(script=lambda: SimpleNamespace(label="prep"))
    with pytest.raises(Refused) as e:
        realscripts.start(live, PAGE, cast(Any, loaded), None)
    assert e.value.code == code and str(e.value) == "script: the gate says no"


def test_the_level_motion_opens_its_own_recording_over_the_automatic_one(monkeypatch):
    """The automatic session recording (the real machine's default) gives the tap to the motion's own recording."""
    w = World(monkeypatch, looks=(trusted,), pose=HOME)
    auto = SimpleNamespace(name="auto-1", meta={"auto": True})
    w.live.recs.session_rec = auto
    _loaded, rec, srec = recallevel.Level(
        w.live, w.session, None, (None, None), Wait(w.live, w.session, None)
    )._level_setup(None)
    assert rec is not None and rec.name != auto.name and srec is auto


def test_from_the_park_pose_it_ends_holding_at_home_on_trusted_zeros(monkeypatch):
    w = World(monkeypatch)
    got = w.run()
    assert got["ok"] and got["code"] == "done", got
    assert w.live.vision.calls == 2 and len(w.moves) == 1
    assert w.state == "on" and np.allclose(w.pose, HOME)
    assert zeros.trust_of(w.machine) is zeros.ZeroTrust.HOME_VERIFIED
    assert w.taken == [3]  # (the machine is in use again: the idle park counts from here)


def test_a_leg_whose_zero_alone_was_turned_back_is_named(monkeypatch):
    """REAL, 12-26: leg 4 had turned 4.0 deg on its motor and the others 0.3 at the most; the job said only `calibrated`. All six 2 deg off is no leg's."""

    def write(off):
        def look(world, m):
            world.session.calib = SimpleNamespace(zero=np.radians(off))
            return trusted(world, m)

        return look

    got = World(monkeypatch, looks=(write([0.3, -0.2, 0.1, 0.0, 4.04, -0.3]),), pose=HOME).run()
    assert got["ok"] and got["slid"] == {"4": 4.0} and "motor 5 (leg 4) had slipped 4.0°" in got["why"], got
    got = World(monkeypatch, looks=(write([2.0, 2.1, 1.9, 2.0, 2.3, 1.8]),), pose=HOME).run()
    assert got["ok"] and got["slid"] == {} and "slipped" not in got["why"], got


def test_a_look_at_home_that_was_only_coarse_is_looked_at_again(monkeypatch):
    w = World(monkeypatch, looks=(turns, coarse, trusted))
    assert w.run()["ok"] and w.live.vision.calls == 3


def test_a_move_the_machine_dropped_is_looked_at_and_asked_again(monkeypatch):
    w = World(monkeypatch, looks=(turns, trusted))

    def dropped(go):
        w.session.host.mode, w.pose = None, (PARK + HOME) / 2
        w.move_ends = lambda go: w.arrive()

    w.move_ends = dropped
    assert w.run()["ok"]
    assert len(w.moves) == 2 and w.live.vision.calls == 3


@pytest.mark.parametrize("why", ["moving", CAL_LATE])
def test_an_enable_refused_while_the_platform_or_its_new_zeros_settle_is_asked_again(monkeypatch, why):
    """`cal_late`: the zeros the look just wrote are not yet the daemon's (hwc/serve/machine/orders.py)."""
    w = World(monkeypatch)
    w.settling, w.unsettled = 3, why
    assert w.run()["ok"] and w.settling == 0


NEVER = 10**6  # refusals: more than any wait here asks for


NEAR_HOME = HOME + [0.9, 0.9, 0.9, 0.0, 0.0, 0.0]  # near for the look, not arrived for the settle's own measure


def test_a_move_refused_for_a_reason_that_passes_is_asked_again_at_settle(monkeypatch):
    """#2031: the zeros just written are 11 deg off, so no look has agreed lately; the move home is refused `look_stale` and passes a second later."""
    w = World(monkeypatch, looks=(trusted,), pose=NEAR_HOME)
    w.refuse_starts = [LOOK_STALE, LOOK_STALE]
    got = w.run()
    assert got["ok"] and w.refused_starts == 2 and len(w.moves) == 1, got


def test_a_move_home_refused_for_a_reason_that_passes_is_asked_again_in_the_same_round(monkeypatch):
    """Not given up and looked at again at once (ROUNDS): the same round's move goes when the refusal passes."""
    w = World(monkeypatch)
    w.refuse_starts = [HOST_STALLED] * 3
    got = w.run()
    assert got["ok"] and w.live.vision.calls == 2 and len(w.moves) == 1, got


def test_the_wait_between_move_tries_ends_at_once_on_a_stop(monkeypatch):
    w = World(monkeypatch, looks=(trusted,), pose=NEAR_HOME)
    w.refuse_starts = [LOOK_STALE] * 99
    w.start()
    wait_until(lambda: w.refused_starts >= 3, 10.0, "the move to be asked again")
    w.live.stops.epoch += 1
    assert w.end()["code"] == "stopped" and not w.moves


def test_a_passing_refusal_that_outlasts_its_bound_ends_the_job(monkeypatch):
    monkeypatch.setattr(recalibrate, "PASSING_S", 0.3)
    monkeypatch.setattr(recalwait, "POLL_S", 0.01)
    w = World(monkeypatch, looks=(trusted,), pose=NEAR_HOME)
    w.refuse_starts = [HOST_STALLED] * 999
    got = w.run()
    assert got["code"] == "failed" and w.refused_starts > 1 and not w.moves, got


@pytest.mark.parametrize(("outcome", "ok"), [("stale", False), ("done", True)])
def test_the_settle_move_is_judged_by_its_job_record(monkeypatch, outcome, ok):
    """#2073: the plate stands at home on the reads, but its own move's record says the reads were stale: not calibrated."""
    w = World(monkeypatch, looks=(trusted,), pose=NEAR_HOME)
    w.outcome = outcome
    got = w.run()
    assert got["ok"] is ok, got
    if not ok:
        assert got["code"] == "not_settled" and outcome in got["why"]


@pytest.mark.parametrize("why", ["moving", CAL_LATE])
def test_an_enable_that_stays_refused_ends_the_job_without_a_move(monkeypatch, why):
    w = World(monkeypatch)
    w.settling, w.unsettled = NEVER, why
    got = w.run()
    assert got["code"] == "no_power" and "not now" in got["why"] and not w.moves and "enable" not in w.powers


@pytest.mark.parametrize("how", ["a Stop", "a power release"])
def test_the_wait_for_an_enable_ends_with_a_stop(monkeypatch, how):
    w = World(monkeypatch)
    monkeypatch.setattr(recalibrate, "POWER_S", 60.0)  # (past the time `end` gives the job)
    w.settling, w.unsettled = NEVER, CAL_LATE
    w.start()
    wait_until(lambda: w.settling < NEVER, 10.0, "the first refusal")
    if how == "a Stop":
        w.live.stops.epoch += 1
    else:
        w.job.cancel("power release")
    assert w.end()["code"] == "stopped" and not w.moves and "enable" not in w.powers


def test_the_boards_own_refusal_while_it_moves_is_named_as_the_hosts_is():
    """The board can see motion the host's check just missed: the retry knows both by one code."""

    def refused(*_a, **_k):
        raise RtRpcRefused(f"release: {MOVING}")

    m = resting_machine(client=SimpleNamespace(connected=True, rpc=refused))
    with pytest.raises(Refused) as e:
        m.power("release")
    assert e.value.code == "moving"
    assert MOVING in Path("firmware/g474/core/fw_power.c").read_text()


def test_a_platform_that_never_settles_ends_no_power(monkeypatch):
    monkeypatch.setattr(recalwait, "POLL_S", 0.01)
    w = World(monkeypatch)
    w.settling = 10**6
    assert w.run()["code"] == "no_power" and not w.moves


def test_zeros_never_trusted_at_home_end_not_settled_and_hold(monkeypatch):
    w = World(monkeypatch, looks=(turns,))
    got = w.run()
    assert got["code"] == "not_settled" and w.live.vision.calls == recalibrate.ROUNDS


@pytest.mark.parametrize(("error", "code"), [(None, "no_view"), ("camd is down", "no_camera")])
def test_a_camera_that_does_not_see_the_plate_ends_it_before_anything_moves(monkeypatch, error, code):
    w = World(monkeypatch, looks=(blind,))
    w.live.vision.error = error
    assert w.run()["code"] == code
    assert w.live.vision.calls == recalibrate.TRIES and w.moves == [] and w.state == "off"


def test_a_failed_calibration_is_still_said_by_a_fresh_hub_from_the_journal(monkeypatch):
    """#2045: a new hub (a new journal over the same file) still says the failure, until a later calibration succeeds."""
    w = World(monkeypatch, looks=(turns,))
    assert w.run()["code"] == "not_settled"
    assert w.live.jobs.close("restart") is None  # (the rows on disk, as a clean end leaves them)
    w.live.jobs = jobs.Journal(w.live.jobs.path)
    fresh = recalibrate.Recalibrate(w.live)
    wait_until(lambda: (fresh.view() or {})["result"] is not None, 5.0, "the file to be read")
    view = fresh.view()
    assert view is not None and (said := view["result"]) is not None and (mine := w.job.result) is not None
    assert said["code"] == "not_settled" and said["why"] == mine["why"] and said["at"] == mine["at"]


def test_an_emulated_camera_is_refused_at_the_start(monkeypatch, tmp_path):
    w = World(monkeypatch)
    w.live.jobs = jobs.Journal(tmp_path / "jobs.jsonl")  # (this hub's own journal: no earlier calibration to speak of)
    assert w.job.view() == {"running": False, "step": None, "result": None}
    w.live.vision.emulated = True
    assert w.job.view() is None  # the pages offer no Calibrate
    with pytest.raises(ValueError, match="no camera"):
        w.start()
    assert not w.job.running


def test_a_second_start_is_refused_while_one_runs(monkeypatch):
    w = World(monkeypatch)
    w.move_ends = lambda go: None  # the move goes on
    w.start()
    until_step(w, "home")
    with pytest.raises(ValueError, match="already running"):
        w.start()
    w.job.cancel("test")
    assert w.end()["code"] == "stopped"


@pytest.mark.parametrize("when", ["mid move", "as its last move is certified"])
@pytest.mark.parametrize(
    "how, why",
    [
        ("stop", "a Stop came"),
        ("cancel", "job stop"),
        ("hold", "the hold on the bench ran out"),
        ("person", "a person took the machine over"),
    ],
    ids=["stop", "cancel", "its hold ran out", "a person took over"],
)
def test_what_ends_it_ends_it_where_the_machine_stands(monkeypatch, how, why, when):
    """#1952: the end of the bench hold it was asked for under held the drives, and the job took that for the end of its move and moved home again. From
    then on it is no use of the machine either: that would lift the pin (hwc/serve/machine/idlepark.py) that the hold's end sets."""
    pinned: list = []

    def ends():
        idle, seen = w.live.idle, w.live.lease.seen
        seen.see("h1")
        seen.see = lambda hold_id: None
        idle.pin = lambda why: pinned.append((why, w.job.busy))
        if how == "stop":
            w.live.stops.epoch += 1
        elif how == "cancel":
            w.job.cancel("job stop")
        elif how == "hold":
            holding.take(holding.record_path(), "h1", "me", "a window", now=holding.clock() - 100)
            benchctl.watch_hold(w.live)
        else:
            holding.take(holding.record_path(), "h1", "me", "a window")
            benchctl.admit_claim(w.live, {"type": "claim", "action": "take"}, PAGE + 1)

    def certified(live, page, msg):
        ends()
        live.work.check()  # (as the start's install does)

    if when == "mid move":
        w = World(monkeypatch)
        w.move_ends = lambda go: None
        w.start()
        until_step(w, "home")
        ends()
    else:
        w = World(monkeypatch, looks=(trusted,), pose=HOME + [0.9, 0.9, 0.9, 0.0, 0.0, 0.0])  # near for the look only
        monkeypatch.setattr(recalibrate.realmove, "start", certified)
        w.start()
    got = w.end()
    assert got["code"] == "stopped" and why in got["why"], got
    assert pinned == ([(HOLDS.words.ran_out, False)] if how == "hold" else [])
    assert w.session.host.mode is None and w.live.vision.calls == 1  # held; nothing after it


def test_the_moves_it_ends_keep_it_as_their_reason(monkeypatch):
    w = World(monkeypatch)
    w.state, w.move_ends = "on", lambda go: None
    w.session.host.mode = before = realmove.Go(SimpleNamespace(T=1.0))
    w.start()
    until_step(w, "home")
    home = w.session.host.mode
    w.job.cancel("job stop")
    assert w.end()["code"] == "stopped"
    assert before.cut == "recalibrate" and home.cut == f"recalibrate: stopped: {w.job.result['why']}"


def test_while_it_runs_only_a_stop_or_letting_go_gets_through(monkeypatch):
    w = World(monkeypatch)
    w.move_ends = lambda go: None
    w.start()
    until_step(w, "home")
    p = w.live.policy
    for msg in ({"type": "move"}, {"type": "park"}, {"type": "power", "action": "enable"}, {"type": "mode"}):
        assert "Stop ends it" in (w.job.refusal(msg, p, False) or ""), msg
    assert w.job.refusal({"type": "power", "action": "stop"}, p, True) is None
    assert w.job.refusal({"type": "status"}, p, False) is None
    assert w.job.refusal({"type": "power", "action": "motor", "state": "ask"}, p, False) is None  # a read
    assert "Stop ends it" in w.job.refusal({"type": "power", "action": "motor", "state": "on"}, p, False)
    assert (
        w.job.refusal({"type": "park", "after": 0}, p, False) is None
    )  # it drives nothing: the keeper's last word as its hold ends
    assert w.job.running


@pytest.mark.parametrize(
    "msg",
    [
        {"type": "power", "action": "release"},
        {"type": "power", "action": "motor", "state": "off"},
        {
            "type": "fw",
            "action": "settle",
        },  # the plate let go before a board reset: nothing may turn the drives on again
    ],
)
def test_a_command_that_lets_the_drives_go_goes_through_and_ends_the_job(monkeypatch, msg):
    w = World(monkeypatch)
    w.move_ends = lambda go: None
    w.start()
    until_step(w, "home")
    assert w.job.refusal(msg, w.live.policy, False) is None
    assert w.end()["code"] == "stopped"
    assert w.job.refusal({"type": "move"}, w.live.policy, False) is None  # over: nothing is kept out


def test_with_no_machine_connected_it_is_refused_at_the_start(monkeypatch):
    w = World(monkeypatch)
    w.live.session = None
    with pytest.raises(ValueError, match="no machine"):
        w.start()
    assert not w.job.running


def test_the_page_may_leave_and_the_job_goes_on_with_no_lease(monkeypatch):
    w = World(monkeypatch)
    w.live.lease.holder = None
    assert w.run()["ok"]
    assert w.moves[0][0] is None  # (the move is the machine's own, not a page's that is gone)


def test_somebody_elses_control_ends_it(monkeypatch):
    w = World(monkeypatch)

    def refuse(*a, **k):
        raise ValueError("move: page #9 has control")

    monkeypatch.setattr(recalibrate.realmove, "start", refuse)
    monkeypatch.setattr(recalibrate.benchctl, "holder", lambda live: "page #9 has control")
    w.live.lease.holder = 9
    assert w.run()["code"] == "taken"


@pytest.mark.parametrize(("code", "lets_go"), [("tripped", "clear"), ("drives_off", "release")])
def test_a_faulted_machine_is_brought_out_of_the_fault_first(monkeypatch, code, lets_go):
    w = World(monkeypatch, state="fault", fault_code=code)
    assert w.run()["ok"]
    assert w.powers[0] == lets_go


def test_an_enable_that_switches_a_leg_off_and_on_is_over_before_the_stop(monkeypatch):
    """#2030: a Stop between that leg's F3 0 and its F3 1 leaves it off, and every Enable after it is refused."""
    w = World(monkeypatch, state="fault")
    w.reenable = "on"
    assert w.run()["ok"]
    assert w.powers[:2] == ["enable", "stop"]


@pytest.mark.parametrize("state", ["fault", "off"])
def test_an_enable_that_ends_in_a_fault_ends_the_job_with_the_boards_words(monkeypatch, state):
    """On the way out of a fault (even one of the same text) and on the way home, without waiting POWER_S out."""
    monkeypatch.setattr(recalibrate, "POWER_S", 60.0)
    w = World(monkeypatch, state=state)
    w.reenable, w.fault = "fault", "leg 4: drive does not follow the check stroke of the Enable"
    got = w.run()
    assert (got["code"], got["why"]) == ("no_power", w.fault)
    assert w.powers == ["enable"] and not w.moves


def test_a_session_that_ends_under_it_ends_it(monkeypatch):
    w = World(monkeypatch)
    w.move_ends = lambda go: None
    w.start()
    until_step(w, "home")
    w.live.session = session_stub()
    assert w.end()["code"] == "disconnected"


def test_every_code_it_ends_with_is_declared():
    import ast
    import inspect

    said = {
        n.args[0].value
        for module in (recalibrate, recallevel, recalwait)
        for n in ast.walk(ast.parse(inspect.getsource(module)))
        if isinstance(n, ast.Call)
        and isinstance(n.func, ast.Name)
        and n.func.id == "End"
        and isinstance(n.args[0], ast.Constant)
    }
    assert said and said <= set(recalibrate.CODES)


def test_the_verb_drives_and_wants_the_lease():
    v = verbs.find({"type": "calrun", "action": "recalibrate"})
    assert v is not None and v.drives and v.lease and not v.stop


def _imu_section() -> tuple[str, dict]:
    """The emulator's IMU truth as a stored section (espwire's axes, its gyro fit, an ideal accelerometer)."""
    from host.cal import imucal
    from host.emu import espwire
    from host.sense import imumount as IM

    bias, gain = espwire.gyro_fit()
    return imucal.ACTOR, {
        "A": IM.sensor_axes().tolist(),
        "gyro": {"k": gain.tolist(), "bias_rad_s": bias.tolist(), "tau_s": 0.0},
        "accel": {"k": [1.0, 1.0, 1.0], "bias_g": [0.0, 0.0, 0.0]},
        "level_rad": [0.0, 0.0],
        "r_mm": IM.lever().tolist(),
    }


async def _level_run(monkeypatch, section=True, silent=False, stop_midway=False, session_rec=False):
    """Through the hub on the emulator: the job with the camera stood in for, its result and the live."""
    from host.cal import imucal
    from host.calrun import calreads

    async with emu_server(booted=True) as (c, hub, live):
        pumping(c)
        ws, _ = await claimed_ws(c, hub)
        m = live.session.machine
        store = calreads.store(live.session)
        if section:
            actor, sec = _imu_section()
            store.update(actor, "test section", lambda d: d.__setitem__(imucal.KEY, sec), create=True)
        if silent:  # (the recording's aux tap swallows the lines: a silent IMU on the tape)
            monkeypatch.setattr(realrecord.ServedRecording, "_aux", lambda self, now, m, lost: None)
        home = live.session.ready()[0].home

        class Seen(Camera):
            def __getattr__(self, name):
                return getattr(real, name)

        real, w = cast(Any, live.vision), SimpleNamespace(machine=m, pose=None)
        cam: Any = Seen(w, [])
        cam.coverage = SimpleNamespace(
            epoch=real.coverage.epoch,
            evidence=lambda epoch, max_age_s: None,
            deadline=lambda epoch, max_age_s: time.monotonic() + max_age_s,
        )

        def at_pose(world, machine):
            w.pose = live.session.host.measured()
            w.pose = HOME if np.linalg.norm(w.pose - home) < 3 else w.pose
            return trusted(world, machine)

        cam.looks = [turns, at_pose]
        m.zeros_unverified, m.turns_proof.proven = DOUBT, False
        monkeypatch.setattr(live, "vision", cam)
        if (
            session_rec
        ):  # (an explicit session recording stays open under the level motion: the hub must live through its read)
            await ws.send_str(json.dumps({"type": "rec", "action": "start", "name": "level-sess"}))
            await until(lambda: live.recs.session_rec is not None, 30)
        since = time.perf_counter()
        await ws.send_str(json.dumps({"type": "calrun", "action": "recalibrate"}))
        await until(lambda: live.recal.running, 30)
        if stop_midway:
            await frame_where(ws, lambda f: (f["host"]["recalibrate"] or {}).get("step") == "level", 240)
            await ws.send_str(json.dumps({"type": "power", "action": "stop"}))
        f = await frame_where(
            ws, lambda f: fresh(f, since) and (f["host"]["recalibrate"] or {}).get("result") is not None, 240
        )
        if stop_midway:  # (the Stop's trailing hold brakes the board just after the job's word)
            await until(lambda: live.session.status().state == "stopped", 60)
        sec = store.read().get("imu") or {}
        return {
            "result": f["host"]["recalibrate"]["result"],
            "state": live.session.status().state,
            "level_deg": np.degrees(sec["level_rad"]).tolist() if sec.get("level_rad") is not None else None,
            "level_source": sec.get("level_source"),
        }


def test_through_the_hub_the_level_step_stores_the_level(monkeypatch):
    async def go():
        out = await _level_run(monkeypatch)
        got = out["result"]
        assert got["ok"] and "level not measured" not in got["why"], got
        assert out["level_source"] and max(abs(x) for x in out["level_deg"]) < 0.5, out["level_deg"]
        assert out["state"] == "on"  # (holding at home: never released)

    run(go(), 300)


def test_through_the_hub_the_level_step_reads_an_open_session_recording(monkeypatch):
    async def go():
        out = await _level_run(monkeypatch, session_rec=True)
        got = out["result"]
        assert got["ok"] and "level not measured" not in got["why"], got
        assert out["level_source"] and out["state"] == "on", out

    run(go(), 300)


def test_through_the_hub_a_stop_in_the_level_motion_holds_where_it_stopped(monkeypatch):
    async def go():
        out = await _level_run(monkeypatch, stop_midway=True)
        assert out["result"]["code"] == "stopped", out["result"]
        assert out["state"] == "stopped"  # (braked and holding, not released)

    run(go(), 300)


def test_through_the_hub_a_silent_imu_ends_ok_with_the_level_unmeasured(monkeypatch):
    async def go():
        out = await _level_run(monkeypatch, silent=True)
        got = out["result"]
        assert got["ok"] and "level not measured" in got["why"], got
        assert out["state"] == "on"

    run(go(), 300)


@pytest.mark.parametrize("hung", [False, True])
def test_through_the_hub_a_doubted_machine_ends_at_home_and_trusted(tmp_path, monkeypatch, hung):
    """`hung`: from the fault of an Enable whose leg 4 did not follow the check stroke (#341, #2030)."""
    monkeypatch.setattr(holding, "record_path", lambda: tmp_path / holdrecord.FILE)

    async def go():
        async with emu_server(booted=True) as (c, hub, live):
            pumping(c)
            ws, _ = await claimed_ws(c, hub)
            m, home = live.session.machine, live.session.ready()[0].home

            class Seen(Camera):
                def __getattr__(self, name):
                    return getattr(real, name)

            real, w = cast(Any, live.vision), SimpleNamespace(machine=m, pose=None)
            cam: Any = Seen(w, [])
            cam.coverage = SimpleNamespace(
                epoch=real.coverage.epoch,
                evidence=lambda epoch, max_age_s: None,
                deadline=lambda epoch, max_age_s: time.monotonic() + max_age_s,
            )

            def at_pose(world, machine):
                w.pose = live.session.host.measured()
                w.pose = HOME if np.linalg.norm(w.pose - home) < 3 else w.pose
                return trusted(world, machine)

            cam.looks = [turns, at_pose]
            if hung:
                live.session.drive_power("release")
                # (`off` is said 10 ms before the drives are switched off, and an Enable in between leaves them on: no one_phase then)
                await until(lambda: set(live.session.status().drives) == {"off"}, 60)
                emulator = live.session.emulator
                assert emulator is not None
                emulator.command(f"fault 4 one_phase {1 + int(const('PROVE_TRIES'))}")
                await ws.send_str(json.dumps({"type": "power", "action": "enable"}))
                await until(lambda: live.session.status().state == "fault", 60)
                assert "leg 4: drive does not follow the check stroke" in live.session.status().fault
            m.zeros_unverified, m.turns_proof.proven = DOUBT, False
            monkeypatch.setattr(live, "vision", cam)
            since = time.perf_counter()
            await ws.send_str(json.dumps({"type": "calrun", "action": "recalibrate"}))
            await until(lambda: live.recal.running, 30)
            await ws.send_str(json.dumps({"type": "park"}))
            assert "Stop ends it" in (await next_msg(ws, "refused", 60, re="park"))["message"]
            f = await frame_where(ws, lambda f: fresh(f, since) and f["host"]["recalibrate"]["result"] is not None, 240)
            got = f["host"]["recalibrate"]
            assert got["result"]["ok"], got
            assert not got["running"] and live.session.status().state == "on"
            pose = await asyncio.to_thread(live.session.host.measured)
            # (more: a computer that stood 0.3 s let the camera's word on the move run out, and the job looks again)
            assert cam.calls >= 2
            assert np.linalg.norm(pose[:3] - home[:3]) < 1.0

    run(go(), 300)
