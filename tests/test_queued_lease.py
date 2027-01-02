"""#1868: a command that waited its turn runs only for the client that sent it, under the lease it was sent under (hwc.serve.control
check_run, asked by host/served/realcmd.py run). One that only ends motion, drive power or the use of the machine (the verb table's `only_ends`)
runs with its client gone too, unless another leads by then; a Stop runs whoever leads."""

from hwc.serve.inbox import CAP
from host.session.policy import new_lease
from host.session.holding import HOLDS as holding
from hwc.serve.control import holdrecord
from hwc.serve.control import lease as leases
from hwc.serve.control import bench as benchctl
from hwc.serve.control import admission
from host.session.holding import HOLDS
import contextlib
import json
import threading
from types import SimpleNamespace

import pytest
from hwc.serve.access import ALLOW
from hwc.serve.control.lease import LEASE

from host.contract.verbtable import VERBS
from host.served import realcmd
from host.served.realmove import Go

from hwc.serve.machine.modes import Hold
from tests.livestub import real_live, session_stub
from tests.manualclock import ManualClock
from tests.realws import SlowEnable, claimed_ws, emu_server, enable_on, frame_where, next_msg, rested, run, until

LONG = {"type": "fw", "action": "log"}
ENABLE = {"type": "power", "action": "enable"}
RELEASE = {"type": "power", "action": "release"}
STOP = {"type": "power", "action": "stop"}
CLEAR = {"type": "power", "action": "clear"}
CLAIM = {"type": "claim"}
IDLE = {"type": "mode", "mode": "idle"}
RECORD = {"type": "rec", "action": "start", "name": "x"}  # free: any page records
A, B = 7, 9
STARTS = [
    ENABLE,
    CLEAR,
    {"type": "power", "action": "reboot", "leg": 2},
    {"type": "power", "action": "motor", "state": "on"},
    {"type": "mode", "mode": "balance"},
    {"type": "park"},
    {"type": "fan", "action": "set", "level": 0.5},
]
ENDS = [
    IDLE,
    {"type": "mode", "mode": "move"},  # (a mode the host holds for: Go starts it)
    {"type": "power", "action": "motor", "state": "off"},
    RELEASE,
    {"type": "park", "after": 0},  # (the bench window's last word: the idle park, which comes anyway, now)
]


def words(msg: dict) -> str:
    return " ".join(str(v) for v in msg.values())


# ---- the rule, on the real admission, queue and lease; the handlers record ----
class Hub:
    """hwc's hub (hwc.serve.app `socket`, `leave`) over a RealLive whose command thread is the test (`turn`)."""

    def __init__(self, monkeypatch):
        self.said: list[dict] = []
        self.ran: list[tuple] = []
        self.logged: list[tuple[str, dict]] = []
        log = SimpleNamespace(add=lambda kind, **fields: self.logged.append((kind, fields)))
        self.lease = new_lease(VERBS.policy_for("real"), clock=ManualClock(100.0))
        self.live = real_live(session_stub(log=log), self.said.append, lease=self.lease)
        monkeypatch.setattr(
            realcmd.verbs, "handler_for", lambda table, msg: lambda live, page, m: self.ran.append((page, dict(m)))
        )

    def join(self, page: int, **query: str) -> None:
        """`page` connects with this query: ?hold=<id> as `jobdesk real`'s clients do, ?role=gui as the playground does."""
        app = {ALLOW: SimpleNamespace(own=lambda request: True)}
        leases.on_page(self.lease)(page, SimpleNamespace(app=app, query=query))

    def leave(self, page: int) -> None:
        self.lease.leave(page)
        leases.on_page(self.lease)(page, None)

    def send(self, page: int, msg: dict) -> None:
        assert self.lease.refuses(page, msg) is None
        if self.live.command(msg, page):
            self.lease.take(page, msg)

    def take_over(self, page: int) -> None:
        self.lease.clock.t += LEASE + 0.1  # the holder has been silent past the lease: another page's claim takes it
        self.send(page, dict(CLAIM))
        assert self.lease.holder == page

    def turn(self) -> None:
        self.live.run_queued()

    def refusals(self, page: int) -> list[str]:
        return [m["message"] for m in self.said if m.get("type") == "refused" and m["to"] == page]


@pytest.fixture
def hub(monkeypatch):
    return Hub(monkeypatch)


@pytest.mark.parametrize("msg", STARTS, ids=words)
def test_a_command_whose_page_left_is_refused_and_recorded_and_runs_for_a_page_that_stayed(hub, msg):
    hub.send(A, dict(msg))
    hub.turn()
    assert hub.ran == [(A, msg)] and hub.logged == [], hub.said  # (as it was sent: nothing of the lease is left in it)

    hub.send(A, dict(msg))
    hub.leave(A)
    hub.turn()
    assert len(hub.ran) == 1, f"it ran with its page gone: {hub.ran[1:]}"
    [why] = hub.refusals(A)
    assert "page #7 no longer leads" in why and "left" in why
    [(kind, record)] = hub.logged
    assert kind == "command_not_run" and record["page"] == A and why in record["why"]
    assert (record["re"], record["action"]) == (msg["type"], msg.get("action"))


def test_a_page_that_left_is_not_covered_by_the_one_that_took_the_free_lease(hub):
    hub.send(A, dict(ENABLE))
    hub.leave(A)
    hub.send(B, dict(IDLE))  # nobody held it: B's first command takes it
    hub.turn()
    assert hub.ran == [(B, IDLE)]
    assert "another page took the lease" in hub.refusals(A)[0] and hub.refusals(B) == []


def test_a_command_is_not_run_once_another_page_took_the_lease_even_if_its_page_has_it_back(hub):
    hub.send(A, dict(ENABLE))
    hub.take_over(B)
    hub.turn()
    assert hub.ran == [] and "another page took the lease" in hub.refusals(A)[0]

    hub.take_over(A)
    hub.send(A, dict(ENABLE))
    hub.take_over(B)
    hub.take_over(A)
    hub.send(A, dict(CLEAR))  # sent under the lease A has now
    hub.turn()
    assert hub.ran == [(A, CLEAR)]
    assert len(hub.refusals(A)) == len(hub.logged) == 2


def test_the_rows_that_only_end_something_are_the_ones_tried_here():
    assert {v.name for v in VERBS.rows() if v.only_ends} == {v.name for m in ENDS if (v := VERBS.find(m)) is not None}


@pytest.mark.parametrize("msg", ENDS, ids=words)
def test_a_command_that_only_ends_something_runs_with_its_page_gone(hub, msg):
    """What it was sent to end runs on without it: a certified move is not held because its page left (host/served/realwatch.py watch)."""
    hub.send(A, dict(msg))
    hub.leave(A)
    hub.turn()
    assert hub.ran == [(A, msg)] and hub.refusals(A) == [] and hub.logged == []


@pytest.mark.parametrize("msg", ENDS, ids=words)
@pytest.mark.parametrize("how", ["took it over", "took it once free"])
def test_a_command_that_only_ends_something_does_not_reach_into_another_pages_lease(hub, msg, how):
    hub.send(A, dict(msg))
    if how == "took it over":
        hub.take_over(B)
    else:
        hub.leave(A)
        hub.send(B, dict(CLAIM))
    hub.turn()
    assert hub.ran == [] and len(hub.refusals(A)) == len(hub.logged) == 1


def test_a_hold_outlives_the_page_that_took_the_lease_and_left_too(hub):
    hub.send(A, dict(IDLE))
    hub.take_over(B)
    hub.leave(B)
    hub.turn()
    assert hub.ran == [(A, IDLE)]


@pytest.mark.parametrize("msg", [IDLE, {"type": "park", "after": 0}], ids=words)
@pytest.mark.parametrize("bench", ["its own", "none since", "another's"])
def test_what_only_ends_something_runs_under_its_own_bench_hold_and_after_it_and_not_under_anothers(
    hub, monkeypatch, tmp_path, bench, msg
):
    """The clients of one bench window come and go, each with the window's id (`jobdesk real`): one that left was still the holder's. The end of the window
    ends what was asked for under it, but not this: the keeper's last word (`park --after 0`) may be in the queue then."""
    record = tmp_path / holdrecord.FILE
    monkeypatch.setattr(holding, "record_path", lambda: record)
    monkeypatch.setattr(hub.live.session, "host", SimpleNamespace(mode=None))
    monkeypatch.setattr(hub.live, "hold", lambda *a, **k: None)
    holding.take(record, "h1", "me", "a window")
    benchctl.watch_hold(hub.live)
    hub.join(A, hold="h1")
    hub.send(A, dict(msg))
    hub.leave(A)
    if bench != "its own":
        holding.release(record, "h1")
    if bench == "another's":
        holding.take(record, "h2", "somebody", "their window")
    benchctl.watch_hold(hub.live)
    hub.turn()
    if bench == "another's":
        assert hub.ran == [] and "held by somebody" in hub.refusals(A)[0]
    else:
        assert hub.ran == [(A, msg)], hub.said


def test_a_jobs_waiting_command_is_not_run_once_a_person_took_the_bench_over_though_both_have_left(
    hub, monkeypatch, tmp_path
):
    """#1870: the job's `mode idle` would hold the machine as the person left it; nobody leads, so only the hold it was sent under says so."""
    record = tmp_path / holdrecord.FILE
    monkeypatch.setattr(holding, "record_path", lambda: record)
    holding.take(record, "h1", "me", "a window")
    hub.join(A, hold="h1")
    hub.send(A, dict(IDLE))
    hub.leave(A)
    hub.join(B, role="gui")
    hub.send(B, {"type": "claim", "action": "take", "who": "playground"})
    hub.leave(B)
    hub.turn()
    assert hub.ran == [] and "a person (playground) took the machine over" in hub.refusals(A)[0], hub.said


def test_a_command_waiting_when_somebody_takes_the_bench_is_not_run(hub, monkeypatch, tmp_path):
    monkeypatch.setattr(holding, "record_path", lambda: tmp_path / holdrecord.FILE)
    hub.send(A, dict(ENABLE))
    holding.take(tmp_path / holdrecord.FILE, "h1", "somebody", "a window")
    hub.turn()
    assert hub.ran == [] and "held by somebody" in hub.refusals(A)[0] and len(hub.logged) == 1


def test_a_refused_command_leaves_nothing_for_its_pages_reads_to_wait_for(hub):
    """A page's read waits behind the page's own unfinished command (hwc.serve.control.reads): one that will never run is finished."""
    hub.send(A, dict(ENABLE))
    assert list(hub.live.queued_by_page) == [A]
    hub.take_over(B)
    hub.turn()
    assert len(hub.refusals(A)) == 1 and hub.live.queued_by_page == {}


def test_a_renewed_claim_and_a_lease_that_only_lapsed_change_nothing(hub):
    hub.send(A, dict(ENABLE))
    hub.send(A, dict(CLAIM))
    # (silent past the lease and nobody claimed it: still A's, for a client that waits for its answer sends nothing)
    hub.lease.clock.t += LEASE + 1
    hub.turn()
    assert hub.ran == [(A, ENABLE)]


def test_the_first_command_of_a_free_lease_runs_before_the_hub_has_said_whose_the_lease_is(hub):
    """The command thread may be at the command before hwc's hub has given its page the lease (`Lease.take` comes after `command` returns)."""
    assert hub.live.command(dict(ENABLE), A) is True
    hub.turn()
    assert hub.ran == [(A, ENABLE)], hub.said


def test_a_command_taken_the_moment_it_is_queued_runs_too(hub, monkeypatch):
    """The command thread may take it before the page's own thread does anything more: it is stamped before it is in the queue."""
    put = hub.live.inbox.put

    def put_and_taken(page, msg):
        dropped = put(page, msg)
        hub.turn()
        return dropped

    monkeypatch.setattr(hub.live.inbox, "put", put_and_taken)
    hub.send(A, dict(ENABLE))
    assert hub.ran == [(A, ENABLE)], hub.said


def test_a_command_the_session_refuses_does_not_take_the_lease(hub):
    hub.live.stops.admit("a Stop under way", ("power", "stop"), True, dict(STOP), frozenset())
    hub.send(A, {"type": "mode", "mode": "balance"})
    assert len(hub.refusals(A)) == 1 and hub.live.inbox.qsize() == 0
    assert hub.lease.holder is None, "a page whose only command was refused leads"


def test_a_persons_take_ends_what_the_page_before_it_had_queued(hub, monkeypatch, tmp_path):
    """`claim.take` hands the lease over at once, over a holder that is not silent. What that holder had waiting stays ended when the person
    leaves and it leads again."""
    monkeypatch.setattr(holding, "record_path", lambda: tmp_path / holdrecord.FILE)
    hub.join(B, role="gui")
    hub.send(A, dict(ENABLE))
    hub.send(B, {"type": "claim", "action": "take"})
    assert hub.lease.holder == B
    hub.leave(B)
    hub.send(A, dict(CLAIM))
    assert hub.lease.holder == A
    hub.turn()
    assert hub.ran == [] and "another page took the lease" in hub.refusals(A)[0]


def test_a_free_command_in_the_queue_runs_for_a_page_that_never_led(hub):
    hub.send(A, dict(ENABLE))
    hub.send(B, dict(RECORD))
    hub.turn()
    assert hub.ran == [(A, ENABLE), (B, RECORD)] and hub.lease.holder == A and hub.logged == []


# ---- the same on the emulated machine, through the server's sockets ----
class Long:
    """A running command that keeps the command thread until `end` is set (a certification may take CERTIFY_S)."""

    def __init__(self, monkeypatch):
        self.began, self.end = threading.Event(), threading.Event()
        monkeypatch.setitem(realcmd.REAL_HANDLERS, LONG["type"], self)

    def __call__(self, live, page, msg):
        self.began.set()
        assert self.end.wait(120)


@contextlib.asynccontextmanager
async def _long_command_running(monkeypatch):
    """(client, hub, live, what reached the G474, the long command, page A's socket and id): the booted machine stopped and at rest, A leads and its
    long command runs; the idle park is pinned, as after a bench hold that ran out (#953)."""
    long = Long(monkeypatch)
    async with emu_server(booted=True) as (c, hub, live):
        a, me = await claimed_ws(c, hub)
        await frame_where(a, rested())
        live.idle.pin(HOLDS.words.ran_out)
        power = SlowEnable(live.session.machine)
        try:
            await a.send_str(json.dumps(LONG))
            await until(long.began.is_set)
            yield c, hub, live, power, long, a, me
        finally:
            long.end.set()


async def _queue(ws, live, msg: dict) -> None:
    """`msg` sent, and waiting behind the long command."""
    before = live.inbox.qsize()
    await ws.send_str(json.dumps(msg))
    await until(lambda: live.inbox.qsize() == before + 1)


def _not_run(live) -> list[dict]:
    return live.session.log.events("command_not_run")


def test_emu_an_enable_whose_page_left_is_refused_and_recorded_and_the_machine_stays_as_it_was(monkeypatch):
    async def go():
        async with _long_command_running(monkeypatch) as (_, hub, live, power, long, a, me):
            await _queue(a, live, ENABLE)
            await a.close()
            await until(lambda: hub.lease.holder is None)
            long.end.set()
            await until(lambda: _not_run(live) or power.calls)
            assert power.calls == [], "an Enable went to the G474 with the page that sent it gone"
            [record] = _not_run(live)
            assert (record["re"], record["action"], record["page"]) == ("power", "enable", me)
            assert f"page #{me} no longer leads" in record["why"] and "left" in record["why"]
            assert live.idle.pinned == HOLDS.words.ran_out, "the Enable that never ran took the machine from the pin"
            assert live.session.status().state == "stopped"

    run(go())


def test_emu_an_enable_whose_page_stayed_runs(monkeypatch):
    async def go():
        async with _long_command_running(monkeypatch) as (_, _, live, power, long, a, _):
            await _queue(a, live, ENABLE)
            long.end.set()
            await frame_where(a, lambda f: f["host"]["power"]["state"] == "on")
            assert power.calls == ["enable"] and _not_run(live) == [] and live.idle.pinned is None
            await a.close()

    run(go())


def test_emu_an_enable_is_refused_to_its_page_once_another_client_took_over(monkeypatch):
    async def go():
        async with _long_command_running(monkeypatch) as (c, hub, live, power, long, a, me):
            await _queue(a, live, ENABLE)
            hub.lease.last -= LEASE + 1  # A is silent past the lease
            b, _ = await claimed_ws(c, hub)
            long.end.set()
            refused = await next_msg(a, "refused", re="power")
            assert "another page took the lease" in refused["message"]
            assert power.calls == [] and [r["page"] for r in _not_run(live)] == [me]
            await b.send_str(json.dumps(ENABLE))  # B leads: its own goes
            await until(lambda: power.calls == ["enable"])
            await a.close()
            await b.close()

    run(go())


def test_emu_a_mode_idle_whose_page_left_stops_the_go_it_was_sent_to_stop(monkeypatch):
    """The CLI's way: it sends `mode idle` and leaves, while the hub still runs another command (#1897)."""

    async def go():
        long = Long(monkeypatch)
        async with emu_server(booted=True) as (c, hub, live):
            a, _ = await claimed_ws(c, hub)
            await enable_on(a, live)
            home = list(live.session.ready()[0].home)
            await a.send_str(json.dumps({"type": "move", "target": home, "speed": 0.05}))
            await next_msg(a, "planned", timeout=90)
            going = live.session.host.mode
            assert isinstance(going, Go)
            await until(lambda: going.t0 is not None, 60)
            try:
                await a.send_str(json.dumps(LONG))
                await until(long.began.is_set)
                await _queue(a, live, IDLE)
                await a.close()
                await until(lambda: hub.lease.holder is None)
                assert live.session.host.mode is going, "a certified move runs on when its page leaves"
            finally:
                long.end.set()
            await until(lambda: _not_run(live) or live.session.host.mode is not going, 30)
            assert _not_run(live) == [] and isinstance(live.session.host.mode, Hold)
            assert going.t0 is not None and live.session.clock.now() < going.t0 + going.plan.T, "it ended by itself"
            assert live.session.status().state == "on"

    run(go())


def test_emu_a_stop_from_anyone_goes_at_once_and_a_release_goes_with_its_page_gone(monkeypatch):
    async def go():
        async with _long_command_running(monkeypatch) as (c, hub, live, power, long, a, _):
            b = await c.ws_connect("/ws")
            await next_msg(b, "hello")
            await b.send_str(json.dumps(STOP))  # B never led
            await until(lambda: "stop" in power.answered)
            assert not long.end.is_set()  # the Stop did not wait behind the long command
            await _queue(a, live, RELEASE)
            await a.close()
            await until(lambda: hub.lease.holder is None)
            long.end.set()
            await until(lambda: "release" in power.answered)
            assert _not_run(live) == []
            await b.close()

    run(go())


# ---- a command that has no use for the machine takes no lease (#1890) ----
WAIT = {"type": "park", "after": 20.0}


def test_saying_how_long_the_hold_waits_takes_no_lease(hub):
    """Whoever takes the lease stops the idle park's own move: the bench release that said `park --after 20` stopped the park of its own job's keeper."""
    hub.send(A, dict(WAIT))
    hub.turn()
    assert hub.ran == [(A, WAIT)] and benchctl.holder(hub.live) is None and hub.lease.holder is None

    hub.send(B, dict(CLAIM))
    hub.lease.clock.t += LEASE - 0.1
    hub.send(B, dict(WAIT))  # (from the page that leads it renews, as each of its commands does)
    hub.lease.clock.t += 0.2
    assert hub.lease.holder == B and benchctl.holder(hub.live) is not None


def test_the_wait_is_refused_while_another_page_leads_and_leaves_a_lapsed_lease_as_it_is(hub):
    hub.send(B, dict(CLAIM))
    assert not admission.leads(hub.live, WAIT, A)
    hub.lease.clock.t += LEASE + 0.1
    hub.send(A, dict(WAIT))
    hub.turn()
    assert hub.ran == [(A, WAIT)] and hub.refusals(A) == [] and hub.lease.holder == B
    hub.send(A, dict(IDLE))  # any other command: a lapsed lease is still taken by a claim only
    assert "page #9 has control" in hub.refusals(A)[0]


def test_only_the_wait_of_the_idle_park_takes_no_lease():
    assert {(v.name, v.unled) for v in VERBS.rows() if v.unled} == {("park", ("after",))}


def test_a_command_the_full_queue_refuses_ends_nothing_that_was_asked_before_it(hub):
    hub.send(A, dict(IDLE))
    hub.send(A, {"type": "mode", "mode": "balance"})  # a start, queued
    for _ in range(CAP - hub.live.inbox.qsize()):
        hub.live.inbox.put(B, dict(WAIT))
    hub.send(A, {"type": "mode", "mode": "balance"})  # another start: refused, so it ends nothing
    assert "the host is behind" in hub.refusals(A)[-1]
    hub.turn()
    assert [m["mode"] for _, m in hub.ran if m["type"] == "mode"] == ["idle", "balance"]


def test_an_end_of_the_starts_that_the_full_queue_refuses_ends_them_all_the_same(hub):
    hub.send(A, {"type": "mode", "mode": "balance"})  # a start, queued
    for _ in range(CAP - hub.live.inbox.qsize()):
        hub.live.inbox.put(B, dict(WAIT))
    hub.send(A, dict(IDLE))
    assert "the host is behind" in hub.refusals(A)[-1]
    hub.turn()
    assert [m for _, m in hub.ran if m["type"] == "mode"] == []
