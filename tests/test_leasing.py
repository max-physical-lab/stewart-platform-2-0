"""hwc.serve.control: one lease model for the emulated and the real machine, through the session's admit (host/served/realcmd.py) with
fake sessions: no plant, no server."""

from host.session.policy import new_lease
from host.session.holding import HOLDS as holding
from hwc.ops import durable
from hwc.serve.control import admission
from hwc.serve.control import holdrecord
from hwc.serve.control import lease as leases
from hwc.serve.control import bench as benchctl
from host.session.holding import HOLDS
import errno
import os
import threading
from types import SimpleNamespace

import pytest
from hwc.serve.access import ALLOW, Allow
from hwc.serve.control.lease import LEASE


from host.served import realcmd
from host.base.clock import Clock as LinkClock
from host.contract.verbtable import VERBS
from tests.manualclock import ManualClock
from tests.livestub import host_stub, live_stub, runner_stub, snapshot_of


def _live(kind: str, paused: bool = False):
    out: list = []
    lease = new_lease(VERBS.policy_for(kind), clock=ManualClock(100.0))
    gate = SimpleNamespace(paused=paused, pause=lambda on: None)
    live = live_stub(
        _out=out.append,
        lease=lease,
        idle=_IdlePark(),
        gate=gate,
        still=None,
        spec=SimpleNamespace(kind=kind),
        policy=VERBS.policy_for(kind),
        session=SimpleNamespace(
            clock=LinkClock(), machine=None, host=host_stub(), runner=runner_stub()
        ),  # (a connected machine: not an AbsentMachine)
    )
    live.snapshot = snapshot_of(live)
    return live, out


def _admit(kind):
    return realcmd.admit


APP = {ALLOW: Allow.parse("", siblings=[8731])}  # the hub's app: its siblings (host/tools/hubs.py ports)


def _req(role=None, origin: str | None = "http://h:8710", host="h:8710"):
    return SimpleNamespace(
        headers={} if origin is None else {"Origin": origin},
        host=host,
        query={} if role is None else {"role": role},
        app=APP,
    )


@pytest.mark.parametrize("kind", ["emu", "real"])
def test_first_command_takes_a_free_lease_and_another_page_is_refused(kind):
    live, out = _live(kind)
    admit = _admit(kind)
    mode = {"type": "mode", "mode": "idle"}
    assert admit(live, mode, 7) is True  # nobody holds it: taken (and the hub gives page 7 the lease)
    live.lease.take(7, mode)
    assert admit(live, mode, 8) is False
    assert (
        out[-1]["to"] == 8
        and out[-1]["re"] == "mode"
        and "page #7" in out[-1]["message"]
        and "has control" in out[-1]["message"]
    )
    assert admit(live, {"type": "power", "action": "stop"}, 8) is True  # Stop and a script's Stop: every page's
    assert admit(live, {"type": "stopScript"}, 8) is True
    assert (
        admit(live, {"type": "power", "action": "release"}, 8) is False
    )  # Release: the holder's (guarded on every kind)
    assert admit(live, {"type": "claim", "who": "bench script " * 9}, 7) == "claimed"
    who = ("bench script " * 9)[: leases.WHO_MAX]
    assert leases.lease_frame(live) == {"holder": 7, "who": who, "ttl": LEASE, "held": False}
    assert "(bench script" in leases.not_leading(live, mode)


@pytest.mark.parametrize("kind", ["emu", "real"])
def test_lapsed_lease_is_taken_by_a_claim_only(kind, monkeypatch):
    live, out = _live(kind)
    admit, mode = _admit(kind), {"type": "mode", "mode": "idle"}
    live.lease.take(7, mode)
    live.lease.clock.t += LEASE + 0.1
    assert leases.STRICT_TAKEOVER is True  # only a claim takes a lapsed lease
    assert admit(live, mode, 8) is False and admit(live, {"type": "claim"}, 8) == "claimed"
    monkeypatch.setattr(
        admission, "STRICT_TAKEOVER", False
    )  # before the strict rule, a lapsed lease was any page's next command
    assert admit(live, mode, 9) is True


def test_gui_role_needs_its_own_origin_or_a_sibling_hubs():
    lease = new_lease(VERBS.policy_for("real"))
    seen, live = leases.on_page(lease), SimpleNamespace(lease=lease)
    for page, req, role in (
        (1, _req("gui"), "gui"),
        (2, _req("gui", origin=None), "agent"),
        (3, _req("gui", origin="http://evil:1"), "agent"),
        (4, _req(None), "agent"),
        (5, _req("agent"), "agent"),
        (6, _req("gui", origin="http://h:8731"), "gui"),
        (7, _req("gui", origin="http://h:9999"), "agent"),
        (8, _req("gui", origin="http://other:8731"), "agent"),
    ):
        seen(page, req)
        assert leases.role(live, page) == role, page
    seen(1, None)  # left
    assert leases.role(live, 1) == "agent" and leases.role(live, 99) == "agent"


def test_take_is_a_persons_and_hands_the_lease_over(monkeypatch, tmp_path):
    monkeypatch.setenv("SP2_STATE_DIR", str(tmp_path))  # (a takeover is recorded there)
    for kind in ("emu", "real"):
        live, out = _live(kind)
        admit = _admit(kind)
        live.lease.take(7, {"type": "mode", "mode": "idle"})  # a script holds it and renews it
        take = {"type": "claim", "action": "take", "who": "max"}
        assert admit(live, take, 8) is False and out[-1].get("code") == "take_gui_only"
        assert live.lease.holder == 7
        leases.on_page(live.lease)(8, _req("gui"))
        assert admit(live, take, 8) == "claimed" and live.lease.holder == 8 and leases.who(live, 8) == "max"
        assert admit(live, {"type": "claim", "action": "grab"}, 8) is False and "no action" in out[-1]["message"]


@pytest.mark.parametrize("kind", ["emu", "real"])
def test_the_claim_fact_outlives_the_connection_that_made_it(kind):
    live, _ = _live(kind)
    assert benchctl.claim_info(HOLDS, live) is None  # nothing taken yet: nobody to hold a restart for
    admit, mode = _admit(kind), {"type": "mode", "mode": "idle"}
    assert admit(live, {"type": "claim", "who": "bench"}, 7) == "claimed"
    live.lease.take(7, {"type": "claim"})
    live.lease.clock.t += 30
    assert benchctl.claim_info(HOLDS, live) == {"who": "bench", "idle_s": 30.0, "ttl_s": leases.CLAIM_HOLD_S}
    live.lease.leave(7)  # the step's connection closed: the lease is let go, the claim fact is not
    live.lease.clock.t += 60
    assert benchctl.claim_info(HOLDS, live) == {"who": "bench", "idle_s": 90.0, "ttl_s": leases.CLAIM_HOLD_S}
    assert admit(live, mode, 9) is True
    assert benchctl.claim_info(HOLDS, SimpleNamespace(lease=None)) is None


class _IdlePark:
    """What watch_hold tells the idle park (host/served/idlepark.py): the hold it saw, and a pin."""

    def __init__(self) -> None:
        self.hold_id: str | None = None
        self.pinned: str | None = None

    def saw_hold(self, hold_id: str | None) -> None:
        self.hold_id = hold_id

    def pin(self, why: str) -> None:
        self.pinned = why

    def lift(self, why: str) -> None:
        if self.pinned == why:
            self.pinned = None


def test_the_frame_says_the_bench_is_held_with_nobody_leading_and_only_a_take_ends_it(monkeypatch, tmp_path):
    """#1886: between two of its commands a job's connections lead nothing, and the page read "nobody" and offered no way to take over."""
    monkeypatch.setenv("SP2_STATE_DIR", str(tmp_path))  # (the hold record is a file of the hub's state directory)
    live, _ = _live("real")
    nobody = {"holder": None, "who": None, "ttl": None}
    assert leases.lease_frame(live) == {**nobody, "held": False}
    holding.take(holding.record_path(), "h1", "keeper", "a REAL task")
    benchctl.watch_hold(live)
    assert leases.lease_frame(live) == {**nobody, "held": True}
    leases.on_page(live.lease)(8, _req("gui"))
    assert realcmd.admit(live, {"type": "claim"}, 8) is False
    assert realcmd.admit(live, {"type": "claim", "action": "take"}, 8) == "claimed"
    frame = leases.lease_frame(live)
    assert (frame["holder"], frame["held"]) == (8, False)


def test_a_watchdog_pass_inside_a_deliberate_release_never_reads_it_as_a_hold_that_ran_out(monkeypatch, tmp_path):
    """#1451: admit_hold (the command side) ends the hold record and marks the let-go; watch_hold runs on the watchdog thread (reallive.py
    `watchdog`). A pass that falls between the two must not see a hold gone with no let-go, the #953 fault: power held, the idle park pinned,
    the keeper's `park --after 0` refused. Here one pass runs on its own thread inside holding.release."""
    monkeypatch.setenv("SP2_STATE_DIR", str(tmp_path))  # (the hold record is a file of the hub's state directory)
    live, _ = _live("real")
    held: list = []
    live.idle, live.hold = _IdlePark(), lambda why=None, ends=None: held.append(why)
    page = 7
    leases.on_page(live.lease)(page, SimpleNamespace(headers={}, host="h:8710", query={"hold": "h1"}, app=APP))
    holding.take(holding.record_path(), "h1", "keeper", "a REAL task")
    benchctl.watch_hold(live)
    assert live.idle.hold_id == "h1"
    real_release = holding.release

    def release_with_a_watchdog_pass_inside(path, hold_id=None):
        ended = real_release(path, hold_id)
        watchdog = threading.Thread(target=benchctl.watch_hold, args=(live,), name="real-watch")
        watchdog.start()
        watchdog.join(5)
        assert not watchdog.is_alive(), (
            "a watchdog pass waited on the release: the watchdog must never block on the command side"
        )
        return ended

    monkeypatch.setattr(holding, "release", release_with_a_watchdog_pass_inside)
    assert benchctl.admit_hold(live, {"type": "hold", "action": "release"}, page) is None
    benchctl.watch_hold(live)  # the watchdog's next pass
    assert live.idle.pinned != HOLDS.words.ran_out, (
        "a deliberate release read as a hold that ran out (#953 pin): the keeper's wind-down is refused"
    )
    assert held == [None], f"the release must end in one plain hold, the end of work: {held}"


def test_a_watchdog_pass_inside_a_takeover_never_reads_it_as_a_hold_that_ran_out(monkeypatch, tmp_path):
    """#1451: `claim.take` (admit_claim, a person taking the machine over) ends the bench hold and tells the idle park no hold is seen; a watchdog
    pass between the two must not see a hold gone with no let-go, the #953 fault. Here one pass runs on its own thread inside holding.take_over."""
    monkeypatch.setenv("SP2_STATE_DIR", str(tmp_path))  # (the hold record is a file of the hub's state directory)
    live, _ = _live("real")
    held: list = []
    live.idle, live.hold = _IdlePark(), lambda why=None, ends=None: held.append(why)
    holding.take(holding.record_path(), "h1", "keeper", "a REAL task")
    benchctl.watch_hold(live)
    assert live.idle.hold_id == "h1"
    real_take_over = holding.take_over

    def take_over_with_a_watchdog_pass_inside(path, by):
        real_take_over(path, by)
        watchdog = threading.Thread(target=benchctl.watch_hold, args=(live,), name="real-watch")
        watchdog.start()
        watchdog.join(5)
        assert not watchdog.is_alive(), (
            "a watchdog pass waited on the takeover: the watchdog must never block on the command side"
        )

    monkeypatch.setattr(holding, "take_over", take_over_with_a_watchdog_pass_inside)
    assert benchctl.admit_claim(live, {"type": "claim", "action": "take"}, 8) == "claimed"
    benchctl.watch_hold(live)  # the watchdog's next pass
    assert live.idle.pinned != HOLDS.words.ran_out, "a takeover read as a hold that ran out (#953 pin)"
    assert held == [], f"a takeover is no hold that ended unsaid: {held}"
    assert holding.read(holding.record_path()) is None and live.idle.hold_id is None


def test_a_takeover_during_a_watchdog_pass_that_saw_the_hold_is_not_undone_by_it(monkeypatch, tmp_path):
    """A pass that read the hold as live and told the idle park of it after the takeover put the ended hold back: the page read "an agent" over the
    person's own lease, and the next pass took it for a hold that ran out and stopped the person's motion. Here the takeover comes, on its own
    thread, as the pass tells the idle park."""
    monkeypatch.setenv("SP2_STATE_DIR", str(tmp_path))  # (the hold record is a file of the hub's state directory)
    live, _ = _live("real")
    held: list = []
    take = {"type": "claim", "action": "take"}
    person = threading.Thread(target=benchctl.admit_claim, args=(live, take, 8), name="command")

    class Overtaken(_IdlePark):
        def saw_hold(self, hold_id: str | None) -> None:
            if hold_id == "h1":
                person.start()
                person.join(0.5)  # (it ends here when nothing keeps it out of the pass)
            super().saw_hold(hold_id)

    live.idle, live.hold = Overtaken(), lambda why=None, ends=None: held.append(why)
    holding.take(holding.record_path(), "h1", "keeper", "a REAL task")
    benchctl.watch_hold(live)
    person.join(5)
    assert not person.is_alive()
    assert leases.lease_frame(live)["held"] is False
    benchctl.watch_hold(live)  # the watchdog's next pass
    assert (live.idle.pinned, held) == (None, []), "a takeover read as a hold that ran out"


def test_an_unreadable_hold_record_is_told_once_and_the_page_is_offered_the_takeover_that_ends_it(
    monkeypatch, tmp_path
):
    """Everybody is refused past an unknown holder, and the words name a person's Take control as the way out: the page has to offer it."""
    monkeypatch.setenv("SP2_STATE_DIR", str(tmp_path))  # (the hold record is a file of the hub's state directory)
    live, out = _live("real")
    holding.record_path().write_text("{torn")
    for _ in range(3):
        benchctl.watch_hold(live)
    assert len(out) == 1 and "cannot be read" in out[0]["message"], out
    leases.on_page(live.lease)(8, _req("gui"))
    assert realcmd.admit(live, {"type": "mode", "mode": "idle"}, 8) is False
    assert leases.lease_frame(live)["held"] is True
    assert realcmd.admit(live, {"type": "claim", "action": "take"}, 8) == "claimed"
    assert leases.lease_frame(live)["held"] is False
    benchctl.watch_hold(live)
    assert leases.lease_frame(live)["held"] is False


JOB, PERSON, NEXT = 7, 8, 9  # pages: the job's connection (hold h1), the playground, the next job's (hold h2)
MODE = {"type": "mode", "mode": "idle"}
CLAIM = {"type": "claim", "who": "playground"}
RELEASE = {"type": "power", "action": "release"}
HOLD = {"type": "hold", "why": "a REAL task", "who": "agent"}


def _bench(kind: str = "real"):
    """A hub with a job's, a person's and the next job's connection, and `say(page, msg)`: hwc's order (the lease, the session's admit, the lease taken)
    -> "ok", or the refusal's code (None: it has none)."""
    live, out = _live(kind)
    live.idle = _IdlePark()
    live.hold = lambda why=None, ends=None: None
    for page, hold in ((JOB, "h1"), (NEXT, "h2")):
        req = SimpleNamespace(headers={}, host="h:8710", query={"role": "agent", "hold": hold}, app=APP)
        leases.on_page(live.lease)(page, req)
    leases.on_page(live.lease)(PERSON, _req("gui"))

    def say(page, msg):
        if live.lease.refuses(page, msg):
            return "another page leads"
        if not realcmd.admit(live, dict(msg), page):
            return out[-1].get("code")
        live.lease.take(page, msg)
        return "ok"

    return live, say, out


TAKE = {"type": "claim", "action": "take", "who": "playground"}


@pytest.mark.parametrize("lapsed", [False, True])
def test_a_hold_a_person_took_over_from_is_refused_for_good_and_a_restarted_hub_knows_it(monkeypatch, tmp_path, lapsed):
    """#1870. `lapsed`: the hold had run out when the person took over, and its keeper is about to take it again."""
    monkeypatch.setenv("SP2_STATE_DIR", str(tmp_path))
    live, say, out = _bench()
    assert say(JOB, HOLD) == say(JOB, MODE) == "ok"
    if lapsed:
        holding.renew(holding.record_path(), "h1", ttl_s=-1.0)
    assert say(PERSON, TAKE) == "ok" and holding.read(holding.record_path()) is None
    live.lease.leave(PERSON)  # nobody leads now
    restarted, say_again, _ = _bench()
    for hub in (say, say_again):
        for msg in (MODE, {"type": "claim"}, HOLD, *({"type": "hold", "action": a} for a in ("renew", "release"))):
            assert hub(JOB, msg) == "taken_over", msg
        assert hub(JOB, {"type": "power", "action": "stop"}) == "ok"  # everybody's
        assert hub(JOB, {"type": "readiness", "action": "get"}) == "ok"  # a read
    assert "playground" in out[-1]["message"] and "h1" in out[-1]["message"]
    assert restarted.lease.holder is None and holding.read(holding.record_path()) is None
    live.lease.clock.t += LEASE + 0.1  # (a page that only reconnects would be back by now)
    assert say(NEXT, HOLD) == say(NEXT, MODE) == "ok"  # another job is not the one that lost it


def test_no_hold_is_taken_while_the_person_who_took_over_leads(monkeypatch, tmp_path):
    monkeypatch.setenv("SP2_STATE_DIR", str(tmp_path))
    live, say, _ = _bench()
    assert say(JOB, HOLD) == say(JOB, MODE) == say(PERSON, TAKE) == "ok"
    for _ in range(3):  # (the playground renews; the next job's keeper asks)
        live.lease.clock.t += LEASE - 0.5
        assert say(NEXT, HOLD) == "person_has_control"
        assert say(PERSON, {"type": "claim"}) == "ok"
    live.lease.clock.t += LEASE + 0.1  # the page was hidden: its lease lapsed
    assert say(NEXT, HOLD) == "ok"


def test_a_person_who_only_leads_does_not_keep_a_job_from_its_hold(monkeypatch, tmp_path):
    """A lease is not a takeover: the queue's next job takes the bench from a page that claimed an idle machine."""
    monkeypatch.setenv("SP2_STATE_DIR", str(tmp_path))
    _, say, _ = _bench()
    assert say(PERSON, {"type": "claim"}) == say(JOB, HOLD) == "ok"


@pytest.mark.parametrize("scope, answer", [("motion", "outside_scope"), ("bench", "ok")])
def test_a_motion_hold_keeps_its_own_connection_from_the_calibration_that_needs_no_lease(
    monkeypatch, tmp_path, scope, answer
):
    monkeypatch.setenv("SP2_STATE_DIR", str(tmp_path))
    _, say, _ = _bench()
    assert say(JOB, HOLD | {"scope": scope}) == "ok"
    for msg in ({"action": "vision.live", "on": True}, {"action": "vision.measure"}, {"action": "vision.still"}):
        assert say(JOB, {"type": "cal", **msg}) == answer, msg
        assert say(PERSON, {"type": "cal", **msg}) == "ok"  # (the scope is that hold's own limit, nobody else's)
    assert say(JOB, {"type": "readiness", "action": "get"}) == "ok"


def _runs_out(live) -> None:
    """The job's computer slept: its hold ran out, its lease lapsed."""
    holding.renew(holding.record_path(), "h1", ttl_s=-1.0)
    live.lease.clock.t += LEASE + 0.1


@pytest.mark.parametrize(
    ("job_connected", "msg"),
    [(True, CLAIM), (False, CLAIM), (False, MODE), (False, RELEASE)],
    ids=["take-control-on-a-lapsed-lease", "claim", "first-command", "release"],
)
def test_a_person_who_takes_the_machine_once_the_jobs_hold_ran_out_has_taken_it_over(
    monkeypatch, tmp_path, job_connected, msg
):
    """The page's "Take control" is a plain claim once the holder's lease lapsed (web/control/lease.js takeMsg), and with nobody leading its first
    command takes the lease with no claim: the job that wakes finds its bench gone all the same."""
    monkeypatch.setenv("SP2_STATE_DIR", str(tmp_path))
    live, say, _ = _bench()
    assert say(JOB, HOLD) == say(JOB, MODE) == "ok"
    _runs_out(live)
    if not job_connected:
        live.lease.leave(JOB)
    assert say(PERSON, msg) == "ok" and live.lease.holder == PERSON
    assert say(JOB, HOLD) == say(JOB, {"type": "hold", "action": "renew"}) == "taken_over"
    assert say(NEXT, HOLD) == "person_has_control"


def test_a_page_that_only_renews_its_lease_ends_no_jobs_hold(monkeypatch, tmp_path):
    """The renewals are the page's timer's (every second while it is seen), not a person's: a job that took the bench from an open page and lost its
    hold for a moment has it back."""
    monkeypatch.setenv("SP2_STATE_DIR", str(tmp_path))
    live, say, _ = _bench()
    assert say(PERSON, CLAIM) == say(JOB, HOLD) == "ok"
    _runs_out(live)
    assert say(PERSON, CLAIM) == "ok" and live.lease.holder == PERSON
    assert say(JOB, HOLD) == "ok"


@pytest.mark.parametrize(
    ("page", "msg"),
    [
        (NEXT, {"type": "claim", "who": "agent"}),
        (NEXT, MODE),
        (PERSON, {"type": "readiness", "action": "get"}),
        (PERSON, {"type": "power", "action": "stop"}),
    ],
    ids=["an-agents-claim", "an-agents-command", "a-persons-read", "a-persons-stop"],
)
def test_a_lapsed_hold_is_left_to_its_job_by_an_agent_and_by_a_persons_free_verb(monkeypatch, tmp_path, page, msg):
    """Only a person who takes the lease has taken the machine over: an agent has none to take, and what every page may send says nothing of who drives."""
    monkeypatch.setenv("SP2_STATE_DIR", str(tmp_path))
    live, say, _ = _bench()
    assert say(JOB, HOLD) == say(JOB, MODE) == "ok"
    _runs_out(live)
    live.lease.leave(JOB)
    assert say(page, msg) == say(JOB, HOLD) == "ok"


@pytest.mark.parametrize("restarted", [False, True])
def test_a_person_who_took_over_and_reconnects_still_keeps_the_next_job_out(monkeypatch, tmp_path, restarted):
    """A reload, a dropped line or a restarted hub gives the person's page a new number."""
    monkeypatch.setenv("SP2_STATE_DIR", str(tmp_path))
    live, say, _ = _bench()
    assert say(JOB, HOLD) == say(PERSON, TAKE) == "ok"
    live.lease.leave(PERSON)
    if restarted:
        live, say, _ = _bench()
    leases.on_page(live.lease)(20, _req("gui"))
    assert say(20, CLAIM) == say(20, MODE) == "ok"
    assert say(NEXT, HOLD) == "person_has_control" and say(20, MODE) == "ok"


def test_the_next_job_does_not_get_the_bench_in_the_gap_of_a_persons_connection(monkeypatch, tmp_path):
    """Between the drop and the page's next claim nobody leads, and the queue's next job asks as soon as the last one ended."""
    monkeypatch.setenv("SP2_STATE_DIR", str(tmp_path))
    live, say, _ = _bench()
    assert say(JOB, HOLD) == say(PERSON, TAKE) == "ok"
    live.lease.leave(PERSON)
    live.lease.clock.t += LEASE - 0.5
    assert say(NEXT, HOLD) == "person_has_control"
    live.lease.clock.t += 1.0  # gone for good
    assert say(NEXT, HOLD) == "ok"


def test_an_agent_that_comes_and_goes_is_not_the_person_coming_back(monkeypatch, tmp_path):
    """The command-line client is one connection per command: nobody leads between two, and the last claim is an agent's. The LEASE s run from the
    person's own."""
    monkeypatch.setenv("SP2_STATE_DIR", str(tmp_path))
    live, say, _ = _bench()
    assert say(JOB, HOLD) == say(PERSON, TAKE) == "ok"
    live.lease.leave(PERSON)
    for page, msg, next_job in ((30, MODE, "person_has_control"), (31, CLAIM, "ok")):
        live.lease.clock.t += LEASE * 0.6
        assert say(page, msg) == "ok"
        live.lease.leave(page)
        assert say(NEXT, HOLD) == next_job


def test_the_next_jobs_hold_ends_what_the_person_took_over(monkeypatch, tmp_path):
    """A page that took over once, let a job have the bench since and now claims an idle machine only leads."""
    monkeypatch.setenv("SP2_STATE_DIR", str(tmp_path))
    live, say, _ = _bench()
    assert say(JOB, HOLD) == say(PERSON, TAKE) == "ok"
    live.lease.leave(PERSON)
    live.lease.clock.t += LEASE + 0.1
    assert say(NEXT, HOLD) == say(NEXT, {"type": "hold", "action": "release"}) == say(PERSON, CLAIM) == "ok"
    req = SimpleNamespace(headers={}, host="h:8710", query={"role": "agent", "hold": "h3"}, app=APP)
    leases.on_page(live.lease)(21, req)
    assert say(21, HOLD) == "ok"


@pytest.mark.parametrize(
    "unwritable", [{holdrecord.TAKEN_FILE}, {holdrecord.TAKEN_FILE, holdrecord.FILE}], ids=["list", "both"]
)
def test_a_disk_that_takes_no_write_does_not_keep_a_person_from_the_machine(monkeypatch, tmp_path, unwritable):
    monkeypatch.setenv("SP2_STATE_DIR", str(tmp_path))
    live, say, out = _bench()
    assert say(JOB, HOLD) == say(JOB, MODE) == "ok"
    write = durable.replace_file

    def full(path, data, *a, **k):
        if path.name in unwritable:
            raise OSError(errno.ENOSPC, "No space left on device", str(path))
        return write(path, data, *a, **k)

    def no_room(fd, length):  # (APFS: a file is not even cut to nothing on a full disk)
        raise OSError(errno.ENOSPC, "No space left on device")

    monkeypatch.setattr(durable, "replace_file", full)
    monkeypatch.setattr(os, "ftruncate", no_room)
    assert say(PERSON, TAKE) == "ok" and live.lease.holder == PERSON
    [told] = [m for m in out if m["type"] == "error"]
    assert told["to"] == PERSON and "No space left" in told["message"], told
    assert holding.read(holding.record_path()) is None and live.idle.hold_id is None
    assert say(JOB, MODE) == "another page leads" and say(JOB, HOLD) != "ok" and say(PERSON, MODE) == "ok"


def test_a_takeover_the_disk_kept_nothing_of_keeps_the_job_out_once_there_is_room_again(monkeypatch, tmp_path):
    """The job's keeper asks for its hold again within a beat (host/client/keeper.py), and a full disk may take that one."""
    monkeypatch.setenv("SP2_STATE_DIR", str(tmp_path))
    live, say, _ = _bench()
    assert say(JOB, HOLD) == say(JOB, MODE) == "ok"

    def full(path, data, *a, **k):
        raise OSError(errno.ENOSPC, "No space left on device", str(path))

    with monkeypatch.context() as disk:
        disk.setattr(durable, "replace_file", full)
        assert say(PERSON, TAKE) == "ok" and not holding.record_path().exists()
    assert say(JOB, {"type": "hold", "action": "renew"}) != "ok"
    assert say(JOB, HOLD) == "person_has_control" and say(PERSON, MODE) == "ok"
    live.lease.leave(PERSON)
    live.lease.clock.t += LEASE + 0.1
    assert say(NEXT, HOLD) == "ok"


@pytest.mark.parametrize(
    ("name", "text"),
    [
        (holdrecord.TAKEN_FILE, "{"),
        (holdrecord.TAKEN_FILE, '{"h0": {}}'),
        (holdrecord.TAKEN_FILE, "[1]"),
        (holdrecord.FILE, "{"),
        (holdrecord.FILE, "{}"),
    ],
)
def test_a_spoilt_file_is_named_with_the_way_out_and_a_takeover_starts_it_anew(monkeypatch, tmp_path, name, text):
    monkeypatch.setenv("SP2_STATE_DIR", str(tmp_path))
    live, say, out = _bench()
    spoilt = holding.record_path().with_name(name)
    spoilt.write_text(text)
    for msg in (HOLD, MODE):
        assert say(NEXT, msg) != "ok"  # an unknown holder is not a free bench
        assert str(spoilt) in out[-1]["message"] and "move it away" in out[-1]["message"], out[-1]
    assert say(PERSON, TAKE) == "ok" and live.lease.holder == PERSON
    [told] = [m for m in out if m["type"] == "error"]
    assert told["to"] == PERSON and str(spoilt) in told["message"], told
    assert say(PERSON, MODE) == "ok" and say(NEXT, HOLD) == "person_has_control"
    live.lease.leave(PERSON)
    live.lease.clock.t += LEASE + 0.1
    assert say(NEXT, HOLD) == "ok"


def test_a_hold_that_ran_out_with_nobody_taking_over_is_taken_again(monkeypatch, tmp_path):
    monkeypatch.setenv("SP2_STATE_DIR", str(tmp_path))
    _, say, _ = _bench()
    assert say(JOB, HOLD) == "ok"
    holding.renew(holding.record_path(), "h1", ttl_s=-1.0)
    assert say(JOB, {"type": "hold", "action": "renew"}) is None  # refused with no code: it ran out
    assert say(JOB, HOLD) == say(JOB, {"type": "hold", "action": "renew"}) == say(JOB, MODE) == "ok"
