"""The end of work (host/served/idlepark.py): a hold waits, then parks; `park --after` says how long; what stops it from parking by itself. The rules on a
fake served machine with a clock of the test's own, then the whole way once through the hub on the emulated machine: hold, timeout, park pose, released, and a
fault during the wait holds."""

import asyncio
import json
import threading
from types import SimpleNamespace as NS

import numpy as np
import pytest
from hwc.serve.lease import LEASE, Lease

from host.base.refused import (
    HOST_STALLED,
    JOURNAL_LATE,
    LOOK_STALE,
    SETPOINT_MOVED,
    START_UNDER_WAY,
    Reason,
    Refused,
    refused_for,
)
from host.safety import certify
from host.served import idlepark, realmove, realpark
from host.served.jobs import JobRefused
from host.served.realscripts import CertifyTimeout
from host.session import holding, leasing
from host.session.host import Hold
from host.session.scriptrun import AtHome, ScriptRun

from tests.helpers import routine_cmd
from tests.realws import claimed_ws, emu_server, enable_on, home_on, next_msg, pumping, run, until


@pytest.fixture(autouse=True)
def _own_state(tmp_path, monkeypatch):
    monkeypatch.setenv(
        "SP2_STATE_DIR", str(tmp_path)
    )  # (the hold record and the park record are files of a hub's state directory)


class Fake:
    """What IdlePark reads of a RealLive, all of it idle and on."""

    def __init__(self, monkeypatch, kind: str = "real"):
        self.t, self.parked, self.held_still = 100.0, [], []
        self.admitted: list = []  # the Stop count each park was started under
        self.answers: list = []  # what its pages were sent
        monkeypatch.setattr(idlepark.time, "monotonic", lambda: self.t)
        monkeypatch.setattr(realpark, "start", self.start)
        self.fault: str | None = None
        self.s = NS(
            runner=NS(lock=threading.Lock(), tripped=None),
            host=NS(power="on", mode=Hold.__new__(Hold), lost=None),
            machine=NS(status=lambda: NS(fault=self.fault)),
            log=NS(add=lambda *a, **k: None),
        )
        self.live = NS(
            spec=NS(kind=kind),
            planning=None,
            recal=NS(running=False),
            trials=NS(trial=None),
            recs=NS(recording=None),
            stops=NS(epoch=0),
            started_by=None,
            _out=self.answers.append,
            hold=lambda why=None: self.held_still.append(why),
            hold_locked=self.hold_locked,
            hold_after=lambda end, why, session=None: self.held_still.append(why),
            end=NS(guarded=lambda fn, name: lambda: fn()),  # (takes nothing: host/base/threadguard.py guarded)
            snapshot=lambda: (self.s, None),
        )
        self.restart()

    def start(self, live, page, msg, epoch=None) -> None:
        self.parked.append((page, msg))
        self.admitted.append(epoch)

    def hold_locked(self, why, stopped, session=None, label="idle", spec=None) -> None:
        self.s.host.mode = Hold.__new__(Hold)

    def restart(self) -> None:
        """A new hub process on the same state directory: the Stop count is its own again."""
        self.live.stops.epoch, self.live.lease = 0, Lease(clock=lambda: self.t)
        self.idle = self.live.idle = idlepark.IdlePark(self.live)

    def said(self) -> dict:
        """The frame's `park` ({}: none)."""
        return self.idle.view(self.s) or {}

    def after(self, seconds: float) -> list:
        """A pass, `seconds` pass, another: what was parked."""
        self.idle.watch()
        self.t += seconds
        self.idle.watch()
        if self.idle.worker is not None:
            self.idle.worker.join(5)
        return self.parked


def test_a_hold_left_alone_parks_once_after_the_default_wait(monkeypatch):
    f = Fake(monkeypatch)
    assert f.after(idlepark.PARK_AFTER - 1) == [] and f.said()["in_s"] == 1
    assert f.after(1) == [(None, {})]


def test_a_park_is_started_under_the_stop_count_it_was_decided_at(monkeypatch):
    """A Stop between the decision and the thread that starts the park: started under the count of that later moment, the park read the Stop as
    one before it, and the plate moved by itself after a Stop."""
    f = Fake(monkeypatch)

    def a_stop_comes_first(fn, name):
        f.live.stops.epoch += 1
        return lambda: fn()

    f.live.end.guarded = a_stop_comes_first
    assert len(f.after(idlepark.PARK_AFTER)) == 1
    assert f.admitted == [0] and f.live.stops.epoch == 1


def test_park_after_sets_this_waits_length_and_a_motion_starts_the_default_anew(monkeypatch):
    f = Fake(monkeypatch)
    f.idle.watch()
    f.t += idlepark.PARK_AFTER - 1
    f.idle.say(3600)  # more is coming: counted from now
    assert f.after(3599) == []
    f.s.host.mode = object()  # a motion
    f.idle.watch()
    assert f.idle.view(f.s) is None
    f.s.host.mode = Hold.__new__(Hold)
    assert len(f.after(idlepark.PARK_AFTER)) == 1


def test_after_said_while_something_runs_is_the_next_waits(monkeypatch):
    f = Fake(monkeypatch)
    f.live.trials.trial = object()
    f.idle.watch()
    f.idle.say(5)
    assert f.after(60) == [] and f.idle.view(f.s) == {"after_s": 5}
    f.live.trials.trial = None
    assert len(f.after(5)) == 1


@pytest.mark.parametrize(
    "what, why",
    [
        (lambda f: setattr(f.live.stops, "epoch", 1), "after a Stop"),
        (lambda f: setattr(f.s.host, "lost", "no pose"), "pose is unknown"),
        (lambda f: setattr(f.s.runner, "tripped", "too fast"), "guard tripped"),
        (lambda f: f.idle.pin("a hold ran out"), "ran out"),
    ],
)
def test_what_holds_without_parking_says_why(monkeypatch, what, why):
    f = Fake(monkeypatch)
    f.idle.watch()
    what(f)
    assert f.after(idlepark.PARK_AFTER * 2) == [] and why in f.said()["why_not"]


def test_a_fault_or_the_drives_off_counts_nothing_and_a_stop_takes_after_back(monkeypatch):
    f = Fake(monkeypatch)
    f.fault = "leg 2 lost its enable"
    assert f.after(idlepark.PARK_AFTER * 2) == [] and f.idle.since is None
    f.fault, f.s.host.power = None, "off"
    assert f.after(idlepark.PARK_AFTER * 2) == []
    f.s.host.power = "on"
    f.idle.watch()
    f.idle.say(1)
    f.live.stops.epoch = 1  # a Stop, after it was said
    assert f.after(idlepark.PARK_AFTER * 2) == [] and f.idle.after is None


def test_a_stop_pins_the_hold_until_the_machine_is_off_and_on_again_or_works(monkeypatch):
    f = Fake(monkeypatch)
    f.live.trials.trial = object()
    f.idle.watch()
    f.live.stops.epoch, f.live.trials.trial = 1, None  # a Stop ends the work
    assert f.after(idlepark.PARK_AFTER * 2) == []
    f.s.host.power = "stopped"
    f.idle.watch()
    f.s.host.power = "on"  # `power stop`, `power enable`: taken again by hand
    f.idle.taken(1)
    assert len(f.after(idlepark.PARK_AFTER)) == 1


def test_power_enable_takes_the_machine_again_even_when_no_pass_saw_it_off(monkeypatch):
    f = Fake(monkeypatch)
    f.idle.watch()
    f.live.stops.epoch = 1  # `power stop`, `power enable`, both between two passes
    f.idle.taken(1)
    assert len(f.after(idlepark.PARK_AFTER)) == 1


def test_nothing_parks_while_the_bench_is_held(monkeypatch):
    f = Fake(monkeypatch)
    holding.take(
        holding.record_path(), "h1", "me", "hands on the plate", ttl_s=1e9, idle_s=1e9
    )  # (the test's clock jumps hours: the holder renews)
    f.idle.say(1)
    assert f.after(idlepark.PARK_AFTER * 2) == [] and "held by me" in f.said()["waits_for"]
    holding.release(holding.record_path(), "h1")
    assert len(f.after(1)) == 1


def test_nothing_parks_while_a_recalibration_runs_and_the_wait_starts_when_it_ends(monkeypatch):
    f = Fake(monkeypatch)
    f.live.recal.running = True
    assert f.after(idlepark.PARK_AFTER * 2) == []
    f.live.recal.running = False
    assert f.after(idlepark.PARK_AFTER - 1) == [] and len(f.after(1)) == 1


def test_nothing_parks_while_a_page_leads_and_the_wait_starts_when_it_stops(monkeypatch):
    f = Fake(monkeypatch)
    f.idle.watch()
    f.t += idlepark.PARK_AFTER * 2
    f.live.lease.hand(3)  # just heard from
    f.idle.watch()
    assert f.parked == [] and "page #3" in f.said()["waits_for"]
    f.t += LEASE + 1  # silent: its lease lapsed
    assert f.after(idlepark.PARK_AFTER - 1) == [] and len(f.after(1)) == 1


def test_a_holder_come_during_the_certification_pins_nothing(monkeypatch):
    f = Fake(monkeypatch)

    def refused(live, page, msg, epoch=None):
        holding.take(holding.record_path(), "h1", "me", "just now")
        raise ValueError("not run")

    monkeypatch.setattr(realpark, "start", refused)
    f.after(idlepark.PARK_AFTER)
    assert f.idle.pinned is None


@pytest.mark.parametrize(
    "refusal",
    [
        Refused("the setpoint was not seen at rest", code=SETPOINT_MOVED),  # (before the certification)
        JobRefused("the machine moved while it was certified", "j1", code=SETPOINT_MOVED),  # (at the install)
        CertifyTimeout("plan_home: not certified: the certify worker said nothing"),  # (it is restarted)
        refused_for("move", Reason("the last agreeing look is 31 s old", LOOK_STALE)),
        refused_for("not run", Reason("the host stalled 300 ms", HOST_STALLED)),
        Refused("not run: another start is under way", code=START_UNDER_WAY),
        JobRefused("not run: the intent was not saved in time", "j1", code=JOURNAL_LATE),
    ],
    ids=["not at rest", "moved", "worker stuck", "look stale", "host stalled", "another start", "journal late"],
)
def test_a_park_refused_for_what_passes_by_itself_is_tried_again_after_another_wait(monkeypatch, refusal):
    """#1912: pinned for good, the machine stayed powered with nobody at it."""
    f = Fake(monkeypatch)

    def refused(live, page, msg, epoch=None):
        raise refusal

    monkeypatch.setattr(realpark, "start", refused)
    f.after(idlepark.PARK_AFTER)
    assert f.idle.pinned is None
    monkeypatch.setattr(realpark, "start", f.start)
    assert f.after(idlepark.PARK_AFTER - 1) == [] and f.said()["in_s"] == 1
    assert len(f.after(1)) == 1


@pytest.mark.parametrize("taken", [False, True], ids=["left alone", "its bench hold let go later"])
@pytest.mark.parametrize(
    "refusal",
    [Refused("the setpoint was not seen at rest", code=SETPOINT_MOVED), CertifyTimeout("the certify worker is stuck")],
    ids=["not at rest", "worker stuck"],
)
def test_a_stop_before_the_parks_start_is_under_way_pins_whatever_refuses_that_park(monkeypatch, refusal, taken):
    """The Stop found no start to cancel yet, and the next pass, which saw the park's start, took it for a Stop before that work: tried again after
    another wait, the plate moved by itself after a Stop."""
    f = Fake(monkeypatch)

    def stopped_then_refused(live, page, msg, epoch=None):
        live.stops.epoch += 1
        live.planning = certify.Watch({"kind": "move"})
        if taken:
            holding.take(holding.record_path(), "h1", "me", "hands on the plate", ttl_s=1e9, idle_s=1e9)
        f.idle.watch()
        live.planning = None
        raise refusal

    monkeypatch.setattr(realpark, "start", stopped_then_refused)
    f.after(idlepark.PARK_AFTER)
    monkeypatch.setattr(realpark, "start", f.start)
    holding.release(holding.record_path(), "h1")
    assert f.after(idlepark.PARK_AFTER * 2) == [] and "after a Stop" in f.said()["why_not"]


@pytest.mark.parametrize(
    "refusal",
    [
        ValueError("park: the zeros are not checked"),
        JobRefused("a guard tripped", "j1"),
        JobRefused("the disk is full", "j1", code="journal_unsaved"),
        Refused("no way", code="x"),
    ],
)
def test_a_park_refused_for_what_a_person_must_change_is_pinned_and_says_why(monkeypatch, refusal):
    f = Fake(monkeypatch)

    def refused(live, page, msg, epoch=None):
        raise refusal

    monkeypatch.setattr(realpark, "start", refused)
    f.after(idlepark.PARK_AFTER)
    monkeypatch.setattr(realpark, "start", f.start)
    assert f.after(idlepark.PARK_AFTER * 2) == [] and str(refusal) in f.said()["why_not"]


def paused_script(rate: float = 0.0) -> ScriptRun:
    """A script a page paused, its progress at `rate` of full speed."""
    script = ScriptRun("sway", AtHome(np.zeros(6)), 0.0)
    script.progress.want, script.progress.rate = False, rate
    return script


def test_a_paused_script_nobody_leads_waits_like_a_hold_and_is_held_then_parked(monkeypatch):
    """#1914: its end never comes by itself, so the machine stayed powered for good."""
    f = Fake(monkeypatch)
    f.s.host.mode, f.live.recs.recording = paused_script(), object()  # (a routine is recorded: the tape is the run's)
    f.idle.watch()
    assert f.said() == {"in_s": idlepark.PARK_AFTER, "after_s": idlepark.PARK_AFTER}
    assert f.after(idlepark.PARK_AFTER - 1) == [] and f.held_still == []
    assert len(f.after(1)) == 1 and "paused" in f.held_still[0]


def test_a_script_that_plays_is_led_or_is_resumed_is_not_parked(monkeypatch):
    f = Fake(monkeypatch)
    f.s.host.mode = script = paused_script(rate=0.1)  # (still slowing down)
    assert f.after(idlepark.PARK_AFTER * 2) == [] and f.said() == {}
    script.progress.rate = 0.0
    f.live.lease.hand(3)  # its page is there
    f.idle.watch()
    assert "page #3" in f.said()["waits_for"]
    f.t += LEASE + 1
    assert f.after(idlepark.PARK_AFTER - 1) == []
    script.progress.want = True  # another page resumed it in time
    assert f.after(idlepark.PARK_AFTER * 2) == [] and f.held_still == []


def test_a_resume_that_waited_for_the_pass_which_ends_a_paused_script_finds_no_script(monkeypatch):
    """Let in between the decision and the hold, the resume was accepted and its script cut at once."""
    f = Fake(monkeypatch)
    f.s.host.mode = paused_script()
    f.idle.watch()
    found: list = []

    class Lock:
        def __enter__(self):
            return self

        def __exit__(self, *_):
            found.append(f.s.host.mode)  # (the resume's look, host/session/scriptverb.py: it has the lock next)

    f.s.runner.lock = Lock()
    f.t += idlepark.PARK_AFTER
    f.idle.watch()
    assert isinstance(found[0], Hold) and "paused" in f.held_still[0]


def test_a_recording_over_a_plain_hold_is_not_cut_by_a_park(monkeypatch):
    """Only a paused script's tape is the script's own."""
    f = Fake(monkeypatch)
    f.live.recs.recording = object()
    assert f.after(idlepark.PARK_AFTER * 2) == [] and f.idle.since is None


def test_the_idle_parks_own_move_gives_way_to_whoever_takes_the_machine(monkeypatch):
    f = Fake(monkeypatch)
    f.s.host.mode = go = realmove.Go.__new__(realmove.Go)
    go.park = True
    f.idle.watch()
    assert f.held_still == []
    holding.take(holding.record_path(), "h1", "me", "mine now")
    f.idle.watch()
    assert len(f.held_still) == 1
    f.live.started_by = 3  # a page's own `park`: not the idle timer's
    f.idle.watch()
    assert len(f.held_still) == 1


@pytest.mark.parametrize("pin", [lambda f: setattr(f.live.stops, "epoch", 1), lambda f: f.idle.pin("a hold ran out")])
def test_what_pins_a_hold_outlives_the_hub(monkeypatch, pin):
    f = Fake(monkeypatch)
    f.idle.watch()
    pin(f)
    f.idle.watch()
    f.restart()
    f.s.host.power = "unknown"  # (before the first STATUS)
    f.idle.watch()
    f.s.host.power = "on"
    assert f.after(idlepark.PARK_AFTER * 2) == [] and f.said()["why_not"]
    f.s.host.power = "off"  # released: nothing is held to pin
    f.idle.watch()
    f.restart()
    f.s.host.power = "on"
    assert len(f.after(idlepark.PARK_AFTER)) == 1


def test_a_holder_gone_while_the_hub_was_down_is_still_a_fault(monkeypatch):
    f = Fake(monkeypatch)
    holding.take(holding.record_path(), "h1", "me", "a window")
    leasing.watch_hold(f.live)
    f.restart()
    holding.take(
        holding.record_path(), "h1", "me", "a window", now=holding.clock() - 100
    )  # (ran out: the record stays)
    leasing.watch_hold(f.live)
    assert "ran out" in (f.idle.pinned or "") and "ran out" in f.held_still[0]


def test_a_simulated_machines_hub_neither_reads_nor_lifts_the_real_machines_pin(monkeypatch):
    real, sim = Fake(monkeypatch), Fake(monkeypatch, "emu")  # (two hubs on one state directory)
    sim.idle.pin("the simulated machine's")
    real.restart()
    assert real.idle.pinned is None
    real.idle.pin("a fault")
    sim.restart()
    assert sim.idle.pinned is None  # (a new simulated machine each time it is opened)
    sim.idle.pin("the simulated machine's")
    sim.idle.taken(0)  # `power enable` there
    real.restart()
    assert real.idle.pinned == "a fault"


@pytest.mark.parametrize("text", ["{", "[]", "{}"])
def test_a_park_record_that_cannot_be_read_holds(monkeypatch, tmp_path, text):
    (tmp_path / "idlepark.json").write_text(text)
    f = Fake(monkeypatch)
    assert f.after(idlepark.PARK_AFTER * 2) == [] and "cannot be read" in f.said()["why_not"]


def test_with_no_park_record_the_wait_counts(monkeypatch, tmp_path):
    assert not (tmp_path / "idlepark.json").exists()
    f = Fake(monkeypatch)
    assert len(f.after(idlepark.PARK_AFTER)) == 1


def test_a_park_json_an_older_hub_wrote_is_never_read(monkeypatch, tmp_path):
    # Before the records were named per machine every hub wrote this one (a simulated one too): no hub adopts it.
    old = json.dumps({"pinned": "another hub's", "hold": "h9"})
    (tmp_path / "park.json").write_text(old)
    for kind in ("real", "emu"):
        f = Fake(monkeypatch, kind)
        assert (f.idle.pinned, f.idle.hold_id) == (None, None)
    assert len(f.after(idlepark.PARK_AFTER)) == 1 and (tmp_path / "park.json").read_text() == old


@pytest.mark.parametrize("pin", [lambda f: setattr(f.live.stops, "epoch", 1), lambda f: f.idle.pin("a hold ran out")])
def test_park_after_does_not_undo_what_pins_the_hold(monkeypatch, pin):
    f = Fake(monkeypatch)
    f.idle.watch()
    pin(f)
    f.idle.watch()
    f.idle.say(1)
    assert f.after(idlepark.PARK_AFTER * 2) == [] and f.said()["why_not"]


@pytest.mark.parametrize("fault, park", [(None, {"after_s": 5.0, "in_s": 5}), ("leg 2 lost its enable", None)])
def test_park_after_is_answered_with_what_the_idle_park_makes_of_it(monkeypatch, fault, park):
    f = Fake(monkeypatch)
    f.fault = fault
    f.idle.watch()
    idlepark.park(f.live, 3, {"type": "park", "after": 5, "id": "cli-1"})
    [m] = f.answers
    assert (m["type"], m["to"], m["id"], m["ok"]) == ("park", 3, "cli-1", True) and m["data"] == f.said()
    assert m["data"] == park if park else "lost its enable" in m["data"]["why_not"]


def test_after_takes_no_speed(monkeypatch):
    with pytest.raises(ValueError, match="only sets the wait"):
        idlepark.park(None, None, {"type": "park", "after": 5, "speed": 0.5})


@pytest.mark.usefixtures("patient_emulator")
def test_through_the_hub_a_hold_parks_and_releases_and_a_fault_holds(tmp_path, monkeypatch):
    monkeypatch.setattr(holding, "record_path", lambda: tmp_path / holding.FILE)

    async def go():
        async with emu_server(booted=True) as (c, hub, _):
            pumping(c)
            a = await c.ws_connect("/ws?role=agent")
            await next_msg(a, "hello", 120)
            live = hub.live

            async def say(**msg):
                await a.send_str(json.dumps(msg))

            await say(type="claim")
            await enable_on(a, live)
            await say(type="park", after=600)
            await until(lambda: (live.idle.view(live.session) or {}).get("after_s") == 600, 30)
            await say(type="claim")
            await say(type="park", after=2)
            await until(lambda: live.session.status().state == "off", 120)
            assert realpark.at_park(live.session.host.measured())

            await say(type="claim")
            await enable_on(a, live)
            await say(type="park", after=4)
            live.session.emulator.command("fault 2 lose_enable")  # (a drive loses its enable: the machine faults)
            await until(lambda: live.session.status().fault, 60)
            await asyncio.sleep(8.0)
            assert live.session.status().fault and live.session.status().state != "off"
            await a.close()

    run(go(), 240)


@pytest.mark.usefixtures("patient_emulator")
def test_through_the_hub_a_script_paused_by_a_page_that_left_is_parked_and_released(tmp_path, monkeypatch):
    monkeypatch.setattr(holding, "record_path", lambda: tmp_path / holding.FILE)

    async def go():
        async with emu_server(booted=True) as (c, hub, live):
            pumping(c)
            a, _ = await claimed_ws(c, hub)
            await enable_on(a, live, 30)
            await home_on(a, live)
            await a.send_str(json.dumps(routine_cmd(params={"secs": 6.0, "taper": 1.0})))
            await next_msg(a, "frame", timeout=90, mode="script")
            script = live.session.host.mode
            assert isinstance(script, ScriptRun)
            await a.send_str(json.dumps({"type": "script", "action": "pause"}))
            await a.send_str(json.dumps({"type": "park", "after": 3}))
            await until(lambda: script.progress.rate == 0.0 and live.idle.after == 3, 60)
            await a.close()
            await until(lambda: live.session.status().state == "off", 60)
            assert realpark.at_park(live.session.host.measured())

    run(go(), 240)


def test_a_new_hold_after_one_that_ran_out_ends_the_work_and_the_machine_parks(monkeypatch):
    """#1171: a hold that ran out pins (a fault, #953); the next holder's deliberate let-go is the end of work again, and the idle park parks after
    its wait (before, the old pin survived the next job and `park --after` from tools/safeexit.sh was refused)."""
    f = Fake(monkeypatch)
    holding.take(holding.record_path(), "h1", "agent9", "a window")
    leasing.watch_hold(f.live)
    holding.take(
        holding.record_path(), "h1", "agent9", "a window", now=holding.clock() - 100
    )  # (killed: it ran out, the record stays)
    leasing.watch_hold(f.live)
    assert f.idle.pinned == leasing.RAN_OUT
    holding.take(holding.record_path(), "h2", "agent1", "the next job", ttl_s=1e9, idle_s=1e9)
    leasing.watch_hold(f.live)
    f.idle.watch()
    assert f.idle.pinned is None and "held by agent1" in f.said()["waits_for"]
    holding.release(holding.record_path(), "h2")  # (its keeper lets go on purpose: hold.release)
    leasing.let_go(f.live.lease, "h2")
    leasing.watch_hold(f.live)
    f.idle.say(20)
    assert f.after(19) == [] and len(f.after(1)) == 1


@pytest.mark.parametrize("let_go", [True, False], ids=["let go", "ran out"])
def test_a_wind_down_said_under_a_hold_waits_until_the_end_of_that_hold_is_judged(monkeypatch, let_go):
    """A pass of the watchdog (host/served/reallive.py) looks at the idle park first and at the bench hold after it. A park started in the pass that finds
    the hold gone is cancelled as a start of that hold, or, its thread the slower of the two, moves the machine after a hold that ran out (#953)."""
    f = Fake(monkeypatch)
    holding.take(holding.record_path(), "h1", "agent1", "a job", ttl_s=1e9, idle_s=1e9)
    f.idle.watch()
    leasing.watch_hold(f.live)
    f.idle.say(0)
    if let_go:
        holding.release(holding.record_path(), "h1")
        leasing.let_go(f.live.lease, "h1")
    else:
        holding.take(holding.record_path(), "h1", "agent1", "a job", now=holding.clock() - 100)
    f.idle.watch()
    assert f.idle.worker is None, "a park was started"
    assert "just ended" in f.said()["waits_for"]
    leasing.watch_hold(f.live)
    assert f.idle.pinned == (None if let_go else leasing.RAN_OUT)
    assert f.after(0) == ([(None, {})] if let_go else [])


def test_a_move_the_let_go_hold_ends_keeps_that_as_its_reason(monkeypatch):
    f = Fake(monkeypatch)
    f.s.host.mode = go = realmove.Go(NS(T=1.0))
    holding.take(holding.record_path(), "h1", "agent1", "a job", ttl_s=1e9, idle_s=1e9)
    leasing.watch_hold(f.live)
    assert go.cut is None and f.held_still == []
    holding.release(holding.record_path(), "h1")
    leasing.let_go(f.live.lease, "h1")
    leasing.watch_hold(f.live)
    assert f.held_still == [None] and go.cut == "the hold on the bench was let go"


def test_a_new_hold_lifts_only_the_ran_out_pin(monkeypatch):
    f = Fake(monkeypatch)
    f.idle.pin("held after a Stop: `park` parks it, `power enable` takes it again")
    holding.take(holding.record_path(), "h2", "agent1", "the next job")
    leasing.watch_hold(f.live)
    assert "after a Stop" in (f.idle.pinned or "")


def test_park_after_0_winds_down_at_the_next_pass(monkeypatch):
    """#1112: what the keeper (host/client/keeper.py) says when its hold ends: no wait, the same idle park."""
    f = Fake(monkeypatch)
    f.idle.watch()
    f.idle.say(0)
    assert f.after(0) == [(None, {})]


@pytest.mark.parametrize(
    "what, why",
    [
        (lambda f: setattr(f, "fault", "leg 2 lost its enable"), "fault"),
        (lambda f: setattr(f.s.host, "power", "stopped"), "stopped"),
    ],
)
def test_a_wind_down_asked_of_a_machine_that_must_hold_power_says_why_and_parks_nothing(monkeypatch, what, why):
    """#1112: a fault, or a Stop with the drives on, holds power at the measured pose; the hub's status (`park.why_not`) and so the keeper's output say it."""
    f = Fake(monkeypatch)
    f.idle.watch()
    what(f)
    f.idle.say(0)
    assert f.after(0) == [] and why in f.said()["why_not"]
