"""`calrun.recalibrate` (host/served/recalibrate.py): the zeros' whole recovery from the park pose to holding at home, and every way it can end. The
job's own flow on a simulated machine (World); the last test runs it through the hub on the emulated one, with only the camera stood in for."""

from __future__ import annotations

import asyncio
import json
import time
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import numpy as np
import pytest

from host.base import rigdata
from host.base.fwcfg import QOK_ALL
from host.base.linkvocab import MOVING, LinkError, Unanswered
from host.base.refused import Refused
from host.contract import verbs
from host.rtclient.conn import RtRpcRefused
from host.rules import zeros
from host.served import realmove, reboots, recalibrate
from host.served.realreprobe import Waiting
from host.session import holding
from host.session.ready import NotReady
from space.scene import home_pose
from tests.livestub import LeaseStub, host_stub, live_stub, resting_machine, session_stub
from tests.realws import claimed_ws, emu_server, fresh, frame_where, next_msg, pumping, run, until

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
    m.zeros_unverified, m.turns_proven = DOUBT, True
    return {"ok": True, "near": False}, {"ok": True}


def coarse(world, m):
    """A look at home whose own read said it was not there: written, still to be looked at again."""
    return turns(world, m)


def trusted(world, m):
    near = bool(np.allclose(world.pose, HOME, atol=1.0))
    m.zeros_unverified, m.turns_proven = (None, False) if near else (DOUBT, True)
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
        self.settling = 0  # Enables the board refuses while the platform still moves
        self.move_ends = lambda go: self.arrive()
        self.stopped_since = False
        world = self
        machine = resting_machine(
            status=lambda: SimpleNamespace(state=world.state, back=world.back),
            qok=QOK_ALL,
            power=self._power,
            motor_supply=lambda: "on",
            zeros_injected=None,
            zeros_unverified=DOUBT,
            turns_proven=False,
            turns_epoch=0,
            prove_turns=lambda p, e: None,
            end_turns_proven=lambda: None,
        )
        self.machine = machine
        host = host_stub(mode=None, lost=None, measured=lambda: world.pose)
        self.session = session_stub(machine=machine, host=host)
        self.session.ready = lambda: (SimpleNamespace(home=HOME),)
        self.session.require_on = lambda settle=False: None
        self.session.drive_power = self._power
        self.session.reprobe = self._reprobe
        stops = SimpleNamespace(came_since=lambda epoch: world.stopped_since, check=lambda epoch: None)
        self.taken: list[int] = []
        idle = SimpleNamespace(taken=self.taken.append, moved=None)
        self.live = live_stub(session=self.session, stops=stops, idle=idle, lease=LeaseStub(holder=PAGE))
        self.live.hold = self._hold
        self.live.vision = Camera(self, looks)
        monkeypatch.setattr(recalibrate.leasing, "holder", lambda live: None)
        monkeypatch.setattr(recalibrate.powerverb, "energize_locked", self._energize)
        monkeypatch.setattr(recalibrate.realmove, "start", self._start)
        monkeypatch.setattr(recalibrate, "LOOK_S", 5.0)
        monkeypatch.setattr(recalibrate, "POWER_S", 1.0)
        self.job = self.live.recal

    def _power(self, action, *_):
        self.powers.append(action)
        self.state = "off" if action == "release" else "stopped"

    def _energize(self, live, action, leg, epoch):
        if self.settling > 0:
            self.settling -= 1
            raise Refused("the platform is moving", code="moving")
        if self.fault_code is not None and action == "enable":
            code, self.fault_code = self.fault_code, None
            raise Refused("a drive tripped", code=code)
        self.powers.append(action)
        self.state = "off" if action == "clear" else "on"

    def _reprobe(self):
        assert self.state == "off"
        self.boots += 1
        if self.answers:
            self.machine.qok = QOK_ALL
        return [2]

    def _hold(self, *_a, **_k):
        self.session.host.mode = None

    def _start(self, live, page, msg, epoch=None):
        assert self.state == "on" and epoch == 3
        go = realmove.Go(SimpleNamespace(T=1.0))
        self.moves.append((page, msg["target"]))
        self.session.host.mode = go
        self.move_ends(go)

    def arrive(self):
        self.pose, self.session.host.mode = HOME.copy(), None

    def run(self) -> dict:
        self.job.start(PAGE, ("me", "page"), 3)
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


def test_from_the_park_pose_it_ends_holding_at_home_on_trusted_zeros(monkeypatch):
    w = World(monkeypatch)
    got = w.run()
    assert got["ok"] and got["code"] == "done", got
    assert w.live.vision.calls == 2 and len(w.moves) == 1
    assert w.state == "on" and np.allclose(w.pose, HOME)
    assert zeros.trust_of(w.machine) is zeros.ZeroTrust.HOME_VERIFIED
    assert w.taken == [3]  # (the machine is in use again: the idle park counts from here)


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


def test_an_enable_refused_while_the_platform_settles_is_asked_again(monkeypatch):
    w = World(monkeypatch)
    w.settling = 3
    assert w.run()["ok"] and w.settling == 0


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
    monkeypatch.setattr(recalibrate, "POLL_S", 0.01)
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


def test_an_emulated_camera_is_refused_at_the_start(monkeypatch):
    w = World(monkeypatch)
    assert w.job.view() == {"running": False, "step": None, "result": None}
    w.live.vision.emulated = True
    assert w.job.view() is None  # the pages offer no Calibrate
    with pytest.raises(ValueError, match="no camera"):
        w.job.start(PAGE, ("me", "page"), 3)
    assert not w.job.running


def test_a_second_start_is_refused_while_one_runs(monkeypatch):
    w = World(monkeypatch)
    w.move_ends = lambda go: None  # the move goes on
    w.job.start(PAGE, ("me", "page"), 3)
    until_step(w, "home")
    with pytest.raises(ValueError, match="already running"):
        w.job.start(PAGE, ("me", "page"), 3)
    w.job.cancel("test")
    assert w.end()["code"] == "stopped"


@pytest.mark.parametrize("how", ["stop", "cancel"])
def test_a_stop_mid_move_ends_it_where_the_machine_stands(monkeypatch, how):
    w = World(monkeypatch)
    w.move_ends = lambda go: None
    w.job.start(PAGE, ("me", "page"), 3)
    until_step(w, "home")
    if how == "stop":
        w.stopped_since = True
    else:
        w.job.cancel("job stop")
    assert w.end()["code"] == "stopped"
    assert w.session.host.mode is None and w.live.vision.calls == 1  # held; nothing after it


def test_the_moves_it_ends_keep_it_as_their_reason(monkeypatch):
    w = World(monkeypatch)
    w.state, w.move_ends = "on", lambda go: None
    w.session.host.mode = before = realmove.Go(SimpleNamespace(T=1.0))
    w.job.start(PAGE, ("me", "page"), 3)
    until_step(w, "home")
    home = w.session.host.mode
    w.job.cancel("job stop")
    assert w.end()["code"] == "stopped"
    assert before.cut == "recalibrate" and home.cut == f"recalibrate: stopped: {w.job.result['why']}"


def test_while_it_runs_only_a_stop_or_letting_go_gets_through(monkeypatch):
    w = World(monkeypatch)
    w.move_ends = lambda go: None
    w.job.start(PAGE, ("me", "page"), 3)
    until_step(w, "home")
    p = w.live.policy
    for msg in ({"type": "move"}, {"type": "park"}, {"type": "power", "action": "enable"}, {"type": "mode"}):
        assert "Stop ends it" in (w.job.refusal(msg, p, False) or ""), msg
    assert w.job.refusal({"type": "power", "action": "stop"}, p, True) is None
    assert w.job.refusal({"type": "status"}, p, False) is None
    assert w.job.refusal({"type": "power", "action": "motor", "state": "ask"}, p, False) is None  # a read
    assert "Stop ends it" in w.job.refusal({"type": "power", "action": "motor", "state": "on"}, p, False)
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
    w.job.start(PAGE, ("me", "page"), 3)
    until_step(w, "home")
    assert w.job.refusal(msg, w.live.policy, False) is None
    assert w.end()["code"] == "stopped"
    assert w.job.refusal({"type": "move"}, w.live.policy, False) is None  # over: nothing is kept out


def test_with_no_machine_connected_it_is_refused_at_the_start(monkeypatch):
    w = World(monkeypatch)
    w.live.session = None
    with pytest.raises(ValueError, match="no machine"):
        w.job.start(PAGE, ("me", "page"), 3)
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
    monkeypatch.setattr(recalibrate.leasing, "holder", lambda live: "page #9 has control")
    w.live.lease.holder = 9
    assert w.run()["code"] == "taken"


@pytest.mark.parametrize(("code", "lets_go"), [("tripped", "clear"), ("drives_off", "release")])
def test_a_faulted_machine_is_brought_out_of_the_fault_first(monkeypatch, code, lets_go):
    w = World(monkeypatch, state="fault", fault_code=code)
    assert w.run()["ok"]
    assert w.powers[0] == lets_go


@pytest.mark.parametrize("state", ["off", "stopped"])
def test_a_leg_with_no_angle_is_booted_again_before_the_photo(monkeypatch, state):
    w = World(monkeypatch, state=state)
    w.machine.qok = QOK_ALL & ~(1 << 2)
    assert w.run()["ok"]
    assert w.boots == 1


def test_a_leg_the_wait_left_to_a_person_is_booted_again(monkeypatch):
    """#1869: its reboots are used up, and Calibrate is that person."""
    w = World(monkeypatch)
    boots, now = w.session.turns.boots, w.session.clock.now()
    for _ in range(reboots.TRIES):
        boots.tried(2, now)
    assert not boots.due(2, now)
    w.machine.qok = QOK_ALL & ~(1 << 2)
    reprobe, due = w.session.reprobe, []
    w.session.reprobe = lambda: (due.append(boots.due(2, now)), reprobe())
    assert w.run()["ok"] and due == [True]


def test_a_leg_that_stays_silent_ends_it_naming_the_leg(monkeypatch):
    w = World(monkeypatch)
    monkeypatch.setattr(recalibrate, "BOOT_S", 0.2)
    w.machine.qok, w.answers = QOK_ALL & ~(1 << 2), False
    got = w.run()
    assert got["code"] == "no_leg" and "[2]" in got["why"]
    assert w.live.vision.calls == 0 and w.moves == []
    assert w.boots == 1  # (this G474 reports no drive back, so no try is counted or paced: it is asked the once)


def test_a_leg_the_g474_refused_to_boot_ends_it_with_the_g474s_words(monkeypatch):
    """#1913: the job ended on the leg's number alone, though the host had the reason."""
    w = World(monkeypatch)
    monkeypatch.setattr(recalibrate, "BOOT_S", 0.2)
    w.machine.qok, w.answers, w.back = QOK_ALL & ~(1 << 2 | 1 << 4), False, (2, 4)
    boots, turns = w.session.turns.boots, w.session.turns
    w.session.reprobe = lambda: boots.tried(2, w.session.clock.now(), "reboot: the drive holds torque")
    turns.refused[4] = "leg 4: no fresh trusted camera pose"
    got = w.run()
    assert got["code"] == "no_leg" and "[2, 4]" in got["why"]
    assert "leg 2: reboot: the drive holds torque" in got["why"]
    assert "leg 4: no fresh trusted camera pose" in got["why"]


def test_the_end_gives_no_reason_for_a_leg_that_reads_or_whose_boot_was_taken(monkeypatch):
    w = World(monkeypatch)
    monkeypatch.setattr(recalibrate, "BOOT_S", 0.2)
    w.machine.qok, w.answers, w.back = QOK_ALL & ~(1 << 2), False, (2,)
    boots, turns = w.session.turns.boots, w.session.turns
    w.session.reprobe = lambda: boots.tried(2, w.session.clock.now())
    turns.refused[4] = "leg 4: no fresh trusted camera pose"  # (it reads by now)
    assert w.run()["why"] == "legs [2] give no angle"


def test_a_leg_the_g474_did_not_boot_at_once_is_tried_again_while_the_job_waits(monkeypatch):
    """#1913: one refused try, and a leg that the next one would have brought back ended the job."""
    w = World(monkeypatch)
    w.machine.qok, w.answers, w.back = QOK_ALL & ~(1 << 2), False, (2,)
    reprobe = w.session.reprobe

    def second_try_answers():
        w.answers = w.boots > 0
        return reprobe()

    w.session.reprobe = second_try_answers
    assert w.run()["ok"] and w.boots == 2


UNANSWERED = "power reboot: no reply while the link is up"


@pytest.mark.parametrize("lost", [1, 2], ids=["the first try", "a later try"])
def test_a_boot_the_g474_did_not_answer_is_tried_again_while_the_job_waits(monkeypatch, lost):
    """A waiting session's look goes on after it (host/served/realreprobe.py power_step); the job ended as `failed`."""
    w = World(monkeypatch)
    w.machine.qok, w.answers, w.back = QOK_ALL & ~(1 << 2), False, (2,)
    reprobe = w.session.reprobe

    def one_goes_unanswered():
        if w.boots + 1 == lost:
            w.boots += 1
            raise NotReady(UNANSWERED, [2])
        w.answers = w.boots >= lost
        return reprobe()

    w.session.reprobe = one_goes_unanswered
    assert w.run()["ok"] and w.boots == lost + 1


@pytest.mark.parametrize("error", [NotReady(UNANSWERED, [2]), Unanswered(UNANSWERED)], ids=["reboot", "release"])
def test_a_g474_that_never_answers_a_boot_ends_the_job_with_that_reason(monkeypatch, error):
    w = World(monkeypatch)
    monkeypatch.setattr(recalibrate, "BOOT_S", 0.2)
    w.machine.qok, w.back = QOK_ALL & ~(1 << 2), (2,)

    def unanswered():
        raise error

    w.session.reprobe = unanswered
    got = w.run()
    assert got["code"] == "no_leg" and "[2]" in got["why"] and UNANSWERED in got["why"]


def test_a_lost_reply_is_not_the_reason_once_a_later_try_was_answered(monkeypatch):
    w = World(monkeypatch)
    monkeypatch.setattr(recalibrate, "BOOT_S", 0.2)
    w.machine.qok, w.answers, w.back = QOK_ALL & ~(1 << 2), False, (2,)
    reprobe = w.session.reprobe

    def first_goes_unanswered():
        if w.boots == 0:
            w.boots += 1
            raise NotReady(UNANSWERED, [2])
        return reprobe()

    w.session.reprobe = first_goes_unanswered
    assert w.run()["why"] == "legs [2] give no angle" and w.boots > 1


@pytest.mark.parametrize(
    "error, back",
    [(LinkError("the link dropped"), (2,)), (NotReady(UNANSWERED, [2]), None)],
    ids=["the link is gone", "a G474 that reports no drive back"],
)
def test_a_boot_that_no_later_try_can_follow_ends_the_job_at_once(monkeypatch, error, back):
    w = World(monkeypatch)
    w.machine.qok, w.back = QOK_ALL & ~(1 << 2), back

    def failed():
        w.boots += 1
        raise error

    w.session.reprobe = failed
    assert w.run()["code"] == "failed" and w.boots == 1


def test_a_waiting_sessions_own_looks_try_its_legs_again_not_the_job(monkeypatch):
    w = World(monkeypatch)
    monkeypatch.setattr(recalibrate, "BOOT_S", 0.2)
    w.machine.qok, w.answers, w.back = QOK_ALL & ~(1 << 2), False, (2,)
    w.session.waiting = Waiting([2], "the motor power is off", None, True)
    assert w.run()["code"] == "no_leg" and w.boots == 1


def test_a_session_that_ends_under_it_ends_it(monkeypatch):
    w = World(monkeypatch)
    w.move_ends = lambda go: None
    w.job.start(PAGE, ("me", "page"), 3)
    until_step(w, "home")
    w.live.session = session_stub()
    assert w.end()["code"] == "disconnected"


def test_every_code_it_ends_with_is_declared():
    import ast
    import inspect

    tree = ast.parse(inspect.getsource(recalibrate))
    said = {
        n.args[0].value
        for n in ast.walk(tree)
        if isinstance(n, ast.Call)
        and isinstance(n.func, ast.Name)
        and n.func.id == "_End"
        and isinstance(n.args[0], ast.Constant)
    }
    assert said and said <= set(recalibrate.CODES)


def test_the_verb_drives_and_wants_the_lease():
    v = verbs.find({"type": "calrun", "action": "recalibrate"})
    assert v is not None and v.drives and v.lease and not v.stop


@pytest.mark.usefixtures("patient_emulator")
def test_through_the_hub_a_doubted_machine_ends_at_home_and_trusted(tmp_path, monkeypatch):
    monkeypatch.setattr(holding, "record_path", lambda: tmp_path / holding.FILE)

    async def go():
        async with emu_server(booted=True) as (c, hub, live):
            pumping(c)
            ws, _ = await claimed_ws(c, hub)
            m, home = live.session.machine, live.session.ready()[0].home

            class Seen(Camera):
                def __getattr__(self, name):
                    return getattr(real, name)

                def recovery_evidence(self, epoch, max_age_s):
                    return None

                def recovery_deadline(self, epoch, max_age_s):
                    return time.monotonic() + max_age_s

            real, w = live.vision, SimpleNamespace(machine=m, pose=None)
            cam = Seen(w, [])

            def at_pose(world, machine):
                w.pose = live.session.host.measured()
                w.pose = HOME if np.linalg.norm(w.pose - home) < 3 else w.pose
                return trusted(world, machine)

            cam.looks = [turns, at_pose]
            m.zeros_unverified, m.turns_proven = DOUBT, False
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
            assert cam.calls == 2
            assert np.linalg.norm(pose[:3] - home[:3]) < 1.0

    run(go(), 300)
