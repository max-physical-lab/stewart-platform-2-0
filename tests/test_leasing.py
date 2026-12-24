"""host/session/leasing.py: one lease model for the emulated and the real machine, through the session's admit (host/served/realcmd.py) with
fake sessions: no plant, no server."""

import threading
from types import SimpleNamespace

import pytest
from hwc.serve.access import ALLOW, Allow
from hwc.serve.lease import LEASE, Lease

from host.session import holding, leasing
from host.served import realcmd
from host.base.clock import Clock as LinkClock
from host.contract.verbs import policy_for
from tests.manualclock import ManualClock
from tests.livestub import live_stub, snapshot_of


def _live(kind: str, paused: bool = False):
    out: list = []
    lease = Lease(policy_for(kind), clock=ManualClock(100.0))
    gate = SimpleNamespace(paused=paused, pause=lambda on: None)
    live = live_stub(
        _out=out.append,
        lease=lease,
        gate=gate,
        still=None,
        spec=SimpleNamespace(kind=kind),
        policy=policy_for(kind),
        session=SimpleNamespace(clock=LinkClock(), machine=None),  # (a connected machine: not an AbsentMachine)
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
    assert leasing.lease_frame(live) == {"holder": 7, "who": ("bench script " * 9)[: leasing.WHO_MAX], "ttl": LEASE}
    assert "(bench script" in leasing.not_leading(live, mode)


@pytest.mark.parametrize("kind", ["emu", "real"])
def test_lapsed_lease_is_taken_by_a_claim_only(kind, monkeypatch):
    live, out = _live(kind)
    admit, mode = _admit(kind), {"type": "mode", "mode": "idle"}
    live.lease.take(7, mode)
    live.lease.clock.t += LEASE + 0.1
    assert leasing.STRICT_TAKEOVER is True  # only a claim takes a lapsed lease
    assert admit(live, mode, 8) is False and admit(live, {"type": "claim"}, 8) == "claimed"
    monkeypatch.setattr(
        leasing, "STRICT_TAKEOVER", False
    )  # before the strict rule, a lapsed lease was any page's next command
    assert admit(live, mode, 9) is True


def test_gui_role_needs_its_own_origin_or_a_sibling_hubs():
    lease = Lease(policy_for("real"))
    seen, live = leasing.on_page(lease), SimpleNamespace(lease=lease)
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
        assert leasing.role(live, page) == role, page
    seen(1, None)  # left
    assert leasing.role(live, 1) == "agent" and leasing.role(live, 99) == "agent"


def test_take_is_a_persons_and_hands_the_lease_over():
    for kind in ("emu", "real"):
        live, out = _live(kind)
        admit = _admit(kind)
        live.lease.take(7, {"type": "mode", "mode": "idle"})  # a script holds it and renews it
        take = {"type": "claim", "action": "take", "who": "max"}
        assert admit(live, take, 8) is False and out[-1].get("code") == "take_gui_only"
        assert live.lease.holder == 7
        leasing.on_page(live.lease)(8, _req("gui"))
        assert admit(live, take, 8) == "claimed" and live.lease.holder == 8 and leasing.who(live, 8) == "max"
        assert admit(live, {"type": "claim", "action": "grab"}, 8) is False and "no action" in out[-1]["message"]


@pytest.mark.parametrize("kind", ["emu", "real"])
def test_the_claim_fact_outlives_the_connection_that_made_it(kind):
    live, _ = _live(kind)
    assert leasing.claim_info(live) is None  # nothing taken yet: nobody to hold a restart for
    admit, mode = _admit(kind), {"type": "mode", "mode": "idle"}
    assert admit(live, {"type": "claim", "who": "bench"}, 7) == "claimed"
    live.lease.take(7, {"type": "claim"})
    live.lease.clock.t += 30
    assert leasing.claim_info(live) == {"who": "bench", "idle_s": 30.0, "ttl_s": leasing.CLAIM_HOLD_S}
    live.lease.leave(7)  # the step's connection closed: the lease is let go, the claim fact is not
    live.lease.clock.t += 60
    assert leasing.claim_info(live) == {"who": "bench", "idle_s": 90.0, "ttl_s": leasing.CLAIM_HOLD_S}
    assert admit(live, mode, 9) is True
    assert leasing.claim_info(SimpleNamespace(lease=None)) is None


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


def test_a_watchdog_pass_inside_a_deliberate_release_never_reads_it_as_a_hold_that_ran_out(monkeypatch, tmp_path):
    """#1451: admit_hold (the command side) ends the hold record and marks the let-go; watch_hold runs on the watchdog thread (reallive.py
    `watchdog`). A pass that falls between the two must not see a hold gone with no let-go, the #953 fault: power held, the idle park pinned,
    the keeper's `park --after 0` refused. Here one pass runs on its own thread inside holding.release."""
    monkeypatch.setenv("SP2_STATE_DIR", str(tmp_path))  # (the hold record is a file of the hub's state directory)
    live, _ = _live("real")
    held: list = []
    live.idle, live.hold = _IdlePark(), lambda why=None: held.append(why)
    page = 7
    leasing.on_page(live.lease)(page, SimpleNamespace(headers={}, host="h:8710", query={"hold": "h1"}, app=APP))
    holding.take(holding.record_path(), "h1", "keeper", "a REAL task")
    leasing.watch_hold(live)
    assert live.idle.hold_id == "h1"
    real_release = holding.release

    def release_with_a_watchdog_pass_inside(path, hold_id=None):
        ended = real_release(path, hold_id)
        watchdog = threading.Thread(target=leasing.watch_hold, args=(live,), name="real-watch")
        watchdog.start()
        watchdog.join(5)
        assert not watchdog.is_alive(), (
            "a watchdog pass waited on the release: the watchdog must never block on the command side"
        )
        return ended

    monkeypatch.setattr(holding, "release", release_with_a_watchdog_pass_inside)
    assert leasing.admit_hold(live, {"type": "hold", "action": "release"}, page) is None
    leasing.watch_hold(live)  # the watchdog's next pass
    assert live.idle.pinned != leasing.RAN_OUT, (
        "a deliberate release read as a hold that ran out (#953 pin): the keeper's wind-down is refused"
    )
    assert held == [None], f"the release must end in one plain hold, the end of work: {held}"


def test_a_watchdog_pass_inside_a_takeover_never_reads_it_as_a_hold_that_ran_out(monkeypatch, tmp_path):
    """#1451: `claim.take` (admit_claim, a person taking the machine over) ends the bench hold and tells the idle park no hold is seen; a watchdog
    pass between the two must not see a hold gone with no let-go, the #953 fault. Here one pass runs on its own thread inside holding.release."""
    monkeypatch.setenv("SP2_STATE_DIR", str(tmp_path))  # (the hold record is a file of the hub's state directory)
    live, _ = _live("real")
    held: list = []
    live.idle, live.hold = _IdlePark(), lambda why=None: held.append(why)
    holding.take(holding.record_path(), "h1", "keeper", "a REAL task")
    leasing.watch_hold(live)
    assert live.idle.hold_id == "h1"
    real_release = holding.release

    def release_with_a_watchdog_pass_inside(path, hold_id=None):
        ended = real_release(path, hold_id)
        watchdog = threading.Thread(target=leasing.watch_hold, args=(live,), name="real-watch")
        watchdog.start()
        watchdog.join(5)
        assert not watchdog.is_alive(), (
            "a watchdog pass waited on the takeover: the watchdog must never block on the command side"
        )
        return ended

    monkeypatch.setattr(holding, "release", release_with_a_watchdog_pass_inside)
    assert leasing.admit_claim(live, {"type": "claim", "action": "take"}, 8) == "claimed"
    leasing.watch_hold(live)  # the watchdog's next pass
    assert live.idle.pinned != leasing.RAN_OUT, "a takeover read as a hold that ran out (#953 pin)"
    assert held == [], f"a takeover is no hold that ended unsaid: {held}"
    assert holding.read(holding.record_path()) is None and live.idle.hold_id is None


JOB, PERSON, NEXT = 7, 8, 9  # pages: the job's connection (hold h1), the playground, the next job's (hold h2)
MODE = {"type": "mode", "mode": "idle"}
HOLD = {"type": "hold", "why": "a REAL task", "who": "agent"}


def _bench(kind: str = "real"):
    """A hub with a job's, a person's and the next job's connection, and `say(page, msg)`: hwc's order (the lease, the session's admit, the lease taken)
    -> "ok", or the refusal's code (None: it has none)."""
    live, out = _live(kind)
    live.idle = _IdlePark()
    live.hold = lambda why=None: None
    for page, hold in ((JOB, "h1"), (NEXT, "h2")):
        req = SimpleNamespace(headers={}, host="h:8710", query={"role": "agent", "hold": hold}, app=APP)
        leasing.on_page(live.lease)(page, req)
    leasing.on_page(live.lease)(PERSON, _req("gui"))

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


def test_a_hold_that_ran_out_with_nobody_taking_over_is_taken_again(monkeypatch, tmp_path):
    monkeypatch.setenv("SP2_STATE_DIR", str(tmp_path))
    _, say, _ = _bench()
    assert say(JOB, HOLD) == "ok"
    holding.renew(holding.record_path(), "h1", ttl_s=-1.0)
    assert say(JOB, {"type": "hold", "action": "renew"}) is None  # refused with no code: it ran out
    assert say(JOB, HOLD) == say(JOB, {"type": "hold", "action": "renew"}) == say(JOB, MODE) == "ok"


LAPSED = LEASE + 0.1  # s: what a lease does not outlive


def _join(live, page: int, role: str = "gui", hold: str | None = None) -> None:
    query = {"role": role} | ({"hold": hold} if hold else {})
    leasing.on_page(live.lease)(
        page, SimpleNamespace(headers={"Origin": "http://h:8710"}, host="h:8710", query=query, app=APP)
    )


def _run_out(live) -> None:
    """The job's computer slept: its hold ran out and its lease lapsed, both still on record."""
    holding.renew(holding.record_path(), "h1", ttl_s=-1.0)
    live.lease.clock.t += LAPSED


@pytest.mark.parametrize("first", [{"type": "claim", "who": "playground"}, MODE], ids=["claim", "first command"])
def test_a_person_who_leads_after_a_hold_ran_out_ends_it_for_good(monkeypatch, tmp_path, first):
    """The playground's "Take control" on a lapsed lease is a plain `claim`, and with nobody leading its first command takes the lease."""
    monkeypatch.setenv("SP2_STATE_DIR", str(tmp_path))
    live, say, _ = _bench()
    assert say(JOB, HOLD) == say(JOB, MODE) == "ok"
    _run_out(live)
    if first is MODE:
        live.lease.leave(JOB)
    assert say(PERSON, first) == "ok" and live.lease.holder == PERSON
    for msg in ({"type": "hold", "action": "renew"}, HOLD):
        assert say(JOB, msg) == "taken_over", msg
    assert say(NEXT, HOLD) == "person_has_control"


def test_what_is_no_takeover_leaves_a_hold_that_ran_out_to_its_job(monkeypatch, tmp_path):
    monkeypatch.setenv("SP2_STATE_DIR", str(tmp_path))
    live, say, _ = _bench()
    _join(live, 20, "agent")
    assert say(PERSON, {"type": "claim"}) == say(JOB, HOLD) == "ok"  # a page led already, and the job sends nothing yet
    _run_out(live)
    assert say(PERSON, {"type": "claim"}) == "ok"  # the page renews by itself
    assert say(JOB, HOLD) == "ok"
    _run_out(live)
    live.lease.leave(PERSON)
    assert say(PERSON, {"type": "power", "action": "stop"}) == "ok"  # everybody's: it takes no lease
    assert say(JOB, HOLD) == "ok"
    _run_out(live)
    assert say(20, {"type": "claim"}) == "ok"  # an agent, not a person
    assert say(JOB, HOLD) == "ok"


def test_a_person_who_reconnects_keeps_the_bench_from_the_next_job(monkeypatch, tmp_path):
    monkeypatch.setenv("SP2_STATE_DIR", str(tmp_path))
    live, say, _ = _bench()
    assert say(JOB, HOLD) == say(JOB, MODE) == say(PERSON, TAKE) == "ok"
    live.lease.leave(PERSON)  # the connection dropped
    leasing.on_page(live.lease)(PERSON, None)
    live.lease.clock.t += 2.0
    assert say(NEXT, HOLD) == "person_has_control"
    _join(live, 10)
    assert say(10, MODE) == "ok"
    live.lease.clock.t += LEASE - 0.5
    assert say(NEXT, HOLD) == "person_has_control"
    live.lease.clock.t += 1.0  # gone for good
    assert say(NEXT, HOLD) == say(NEXT, {"type": "hold", "action": "release"}) == "ok"
    _join(live, 21, "agent", hold="h3")
    assert (
        say(10, {"type": "claim"}) == say(21, HOLD) == "ok"
    )  # the takeover ended with the next job's hold: this page only leads


def test_an_agent_that_leads_after_the_person_left_keeps_no_job_from_its_hold(monkeypatch, tmp_path):
    monkeypatch.setenv("SP2_STATE_DIR", str(tmp_path))
    live, say, _ = _bench()
    _join(live, 20, "agent")
    assert say(JOB, HOLD) == say(PERSON, TAKE) == "ok"
    live.lease.clock.t += LAPSED
    assert say(20, {"type": "claim"}) == say(NEXT, HOLD) == "ok"


@pytest.mark.parametrize("lapsed", [False, True])
def test_a_list_that_cannot_be_written_does_not_keep_a_person_from_the_machine(monkeypatch, tmp_path, lapsed):
    monkeypatch.setenv("SP2_STATE_DIR", str(tmp_path))
    live, say, out = _bench()
    assert say(JOB, HOLD) == say(JOB, MODE) == "ok"
    if lapsed:
        _run_out(live)
    real = holding.durable.replace_file

    def full(path, data, **kw):
        if path.name == holding.TAKEN_FILE:
            raise OSError(28, "No space left on device")
        return real(path, data, **kw)

    monkeypatch.setattr(holding.durable, "replace_file", full)
    assert say(PERSON, {"type": "claim"} if lapsed else TAKE) == "ok" and live.lease.holder == PERSON
    assert holding.read(holding.record_path()) is None
    told = [m["message"] for m in out if m["type"] == "error"]
    assert len(told) == 1 and "No space left on device" in told[0] and str(tmp_path) in told[0], told
    assert say(JOB, MODE) != "ok" and say(JOB, HOLD) == "person_has_control"


def test_a_spoilt_list_refuses_a_job_with_the_file_and_what_to_do(monkeypatch, tmp_path):
    monkeypatch.setenv("SP2_STATE_DIR", str(tmp_path))
    _, say, out = _bench()
    (tmp_path / holding.TAKEN_FILE).write_text('{"h9": {}}')
    for msg in (HOLD, MODE):
        assert say(JOB, msg) is None
        assert str(tmp_path / holding.TAKEN_FILE) in out[-1]["message"] and "move the file away" in out[-1]["message"]
