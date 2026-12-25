"""One lease model for the sim and the real machine: who drives, who each connection is, what only a person may do.

hwc.serve.lease holds the lease (holder, last); this module is the rules both sessions apply on top of it, on the session's side:
1. nobody holds it: any page's first lease command is taken, and the hub gives that page the lease;
2. another page holds it and is live (its last taken command < LEASE s ago): refused (hwc's words, or ours naming page and who);
3. a lapsed lease is taken over by `claim` (strict: STRICT_TAKEOVER) — a plain command does not take it;
4. Stop and a script's Stop are every page's on every kind (the verb table's `free`);
5. a page that closes lets it go (hwc);
6. a command that waited in the queue runs only if the page that sent it has held the lease ever since (`stamp`, `check_run`): a lease nobody
   holds is free to take (1), and its holder's queued commands went with it. One that only ends motion, drive power or the use of the machine
   (the verb table's `only_ends`) runs with its page gone too: what it was sent to end may run on (a certified move does). Over another page
   that leads by then only a free verb runs.
`claim.take`: a person's two-step takeover from the playground, `Lease.hand` — taken only from a GUI connection.
A connection is "gui" only when it says so (`?role=gui`) AND its Origin header is this server's own or a sibling hub's (hwc.serve.access
Allow.own: the playground switches hubs without loading again; a browser always sends one; host.client sends none): anything else is "agent". The threat model is misuse and unconsented automation, not a forged browser.
`who` (≤ 40 chars) is what a claim calls itself: shown, never trusted.
Above the lease is the hold (host/session/holding.py), who has the bench for a whole window: while one is live, only connections that name it
(`?hold=<id>`) send what the lease governs; free verbs (the reads, Stop, recordings) stay everybody's. A person's `claim.take` ends it for good, and so
does a person who claims or commands the machine once it ran out: connections that name it are refused what the lease governs (`taken_over`) from then on,
by a restarted hub too, and no other hold is taken while a person's page leads or left less than LEASE s ago (`person_has_control`), until one has been. `hold` takes it, `hold.renew`
carries it on, `hold.release` or running out ends it, and the drives then hold where they stand (`watch_hold`). A hold has a scope
(`hold` with `scope`, holding.Hold.scope): a `motion` one admits its connections the verbs of that scope only (the verb table's `scope`: the motion, observe and
routine verbs; not power off, flash, calibration, zero, restore, inject) and refuses the rest in the verb's own refusal shape, so a trial's refused verb is a
result. No hold: nothing changes."""

from __future__ import annotations

import math
import threading
import weakref
from collections.abc import Callable
from typing import Any

from hwc.serve.access import ALLOW
from hwc.serve.lease import LEASE, Lease

from host.base.refused import HOLD_ENDED, Refused
from host.contract import verbs
from host.safety.certify import Work
from host.session import holding
from host.session.basicmodes import cut

LEASE_RENEW_S = LEASE / 5  # s between a driving client's claims (hello.leaseRenewS)
STRICT_TAKEOVER = True  # a lapsed lease is taken by a claim only (the playground claims)
WHO_MAX = 40
WHY_MAX = 120
WORK = "_work"  # on a command in the queue: its Work (`stamp`; host/served/reallive.py run_command takes it off)
_IMU_HOLDS: weakref.WeakKeyDictionary = (
    weakref.WeakKeyDictionary()
)  # Lease -> {page: the connection's hold on the ESP's IMU stream (`esp hold`, host/served/realcmd.py)}
CLAIM_HOLD_S = 120.0  # s after the last taken command during which the deploy gate holds a real restart (hw-console#14): a multi-step flow has gaps


class Bench:
    """What the hub keeps beside one Lease (hwc's, built by hwc): who is on it, and the work asked for under it."""

    def __init__(self) -> None:
        self.pages: dict[int, dict] = {}  # page -> {"role", "who", "hold"}
        self.last_who: str | None = None  # the latest claim's: it outlives its page (a flow of one connection per step)
        self.used: tuple[str, float] | None = None  # (hold id, when its holder last sent a command)
        self.person_at = -math.inf  # when a person's page last claimed or commanded: `last` is an agent's too
        self.taken_over = False  # a person took over, until the next hold is taken: the record says so too, but not one a full disk refused
        self.unread = False  # the watchdog's last pass could not read the hold record: an unknown holder has the bench
        self.takes = 0  # how often somebody new took the machine (`turn`)
        self.works: weakref.WeakSet[Work] = weakref.WeakSet()  # whoever may still act on one keeps it alive
        self.lock = threading.Lock()  # of `works`


_BENCHES: weakref.WeakKeyDictionary[Lease, Bench] = weakref.WeakKeyDictionary()


def _bench(lease: Lease) -> Bench:
    return _BENCHES.get(lease) or _BENCHES.setdefault(lease, Bench())


def begin(live, work: Work) -> Work:
    """`work` can be ended from now on (`_end`)."""
    bench = _bench(live.lease)
    with bench.lock:
        bench.works.add(work)
    return work


def _end(live, which: Callable[[Work], bool], why: str, code: str | None = None) -> None:
    bench = _bench(live.lease)
    with bench.lock:
        ended = [w for w in bench.works if which(w)]
    for w in ended:
        w.end(why, code)


def _end_under(live, hold: str, why: str) -> None:
    """The bench hold `hold` is over: so is what was asked for under it, and the hub's own under none, which goes on past nobody's window."""
    _end(live, lambda w: w.hold == hold or (w.page, w.hold) == (None, None), why, HOLD_ENDED)


def _takes(live, page) -> None:
    """The lease is about to be `page`'s. Unless it is and has not lapsed, what other pages asked for is over, for good: one that gets the lease back
    before its start is installed was told meanwhile that another leads. A bench hold's connections, one after the other, are one holder's."""
    if live.lease.holder != page or _lapsed(live.lease):
        if (held := live.idle.hold_id) is None or held != names_hold(live, page):
            _bench(live.lease).takes += 1
        _end(live, lambda w: w.page not in (None, page), "another page took the lease")


def turn(live) -> tuple[int, int]:
    """Whose turn it is at the machine: another one once somebody new takes the lease or the bench, or a Stop comes."""
    return _bench(live.lease).takes, live.stops.epoch


def claim_info(live) -> dict | None:
    """/api/deploy `claim`: who last drove the machine and how long ago {who, idle_s, ttl_s} (hwc's gate refuses a restart while idle_s < ttl_s,
    drives on or off); None before any command was taken. The lease is let go when its page leaves, but its `last` stays, so a bench flow that
    opens one connection per step still shows between its steps. A live hold on the bench is the claim whatever was last driven: the holder's window
    has gaps far longer than CLAIM_HOLD_S, and it survives a hub restart (an unreadable record counts as no hold, as the gate counts the unknown)."""
    now = holding.clock()
    try:
        hold = holding.read(holding.record_path(), now)
    except (OSError, ValueError, TypeError):
        hold = None
    if hold:
        return {"who": hold.who, "idle_s": 0.0, "ttl_s": round(min(hold.expires, hold.used + hold.idle_s) - now, 1)}
    lease = None if live is None else live.lease  # (the hub has no session until its machine opens)
    if lease is None or not lease.last:
        return None
    return {"who": _bench(lease).last_who, "idle_s": round(lease.clock() - lease.last, 1), "ttl_s": CLAIM_HOLD_S}


def _info(lease: Lease | None, page) -> dict:
    return {} if lease is None else _bench(lease).pages.get(page, {})


def names_hold(live, page) -> str | None:
    """The bench hold this connection names (`?hold=<id>`), or None."""
    return _info(live.lease, page).get("hold")


def on_page(lease: Lease):
    """hwc Config.on_page for this lease: a page joined (its request) or left (None)."""

    def seen(page: int, request: Any) -> None:
        pages = _bench(lease).pages
        if request is None:
            pages.pop(page, None)
            release_imu_hold(
                lease, page
            )  # (a connection that is gone gives its stream hold back here: no client can leave it on)
            return
        own = request.app[ALLOW].own(request)
        role = "gui" if request.query.get("role") == "gui" and own else "agent"
        pages[page] = {"role": role, "who": None, "hold": request.query.get("hold")}

    return seen


def imu_hold(lease: Lease | None, page: int):
    """A connection's hold on the ESP's IMU stream (`esp hold`), or None."""
    return None if lease is None else _IMU_HOLDS.get(lease, {}).get(page)


def hold_imu(lease: Lease, page: int, hold) -> None:
    """Register a connection's stream hold: given back at `esp release` or by `on_page` when the connection ends."""
    _IMU_HOLDS.setdefault(lease, {})[page] = hold


def pop_imu_hold(lease: Lease | None, page: int):
    """A connection's stream hold, taken off the register (None: it holds none)."""
    return None if lease is None else _IMU_HOLDS.get(lease, {}).pop(page, None)


def release_imu_hold(lease: Lease | None, page: int):
    """Give a connection's stream hold back (its stop runs on its own thread: `recimu.give`)."""
    if (hold := pop_imu_hold(lease, page)) is not None:
        hold.stop()
    return hold


def role(live, page) -> str:
    """ "gui" or "agent" (a page this module never saw: an agent)."""
    return _info(live.lease, page).get("role", "agent")


def who(live, page) -> str | None:
    return _info(live.lease, page).get("who")


def owner_meta(live, page) -> dict:
    """The recording's `who` ({} when the page claimed under no name): who a run is found by (#1005)."""
    name = who(live, page)
    return {"who": name} if name else {}


def gui_refusal(live, msg: dict, page) -> str | None:
    """Why a non-GUI connection may not send this (gui_only), or None."""
    v = verbs.find(msg)
    if v is None:
        return None
    gui = role(live, page) == "gui"
    if "*" in v.gui_only and not gui:
        return f"{v.action or v.type}_gui_only: {v.name} is a person's, from the playground (not an agent's)"
    return None


# A person's takeover is one step for the watchdog: the end of the hold's record and the idle park told that no hold is seen are under this lock, and
# watch_hold reads the one and says the other under it too, so no pass takes the takeover for a hold that ended, nor puts the ended one back (#1451).
# The watchdog never waits on it: a pass that finds it taken skips, and the next pass sees the takeover whole. Only these reads and writes are under it
# (no `live.hold`).
_RELEASE = threading.Lock()


def admit_claim(live, msg: dict, page) -> str:
    """A claim (taken: "claimed", the hub then gives the page the lease) or `claim.take` (a GUI's: the lease is handed over now)."""
    w = msg.get("who")
    lease = live.lease
    if isinstance(w, str) and lease is not None:
        _bench(lease).pages.setdefault(page, {"role": "agent"})["who"] = w[:WHO_MAX]
        _bench(lease).last_who = w[:WHO_MAX]
    if lease is not None:
        _takes(live, page)
    if msg.get("action") == "take" and lease is not None:
        _take_over(live, page)
        lease.hand(page)
    elif lease is not None and lease.holder != page:  # (a renewal is the page's timer's, not a person's)
        person_drives(live, page)
    if lease is not None and role(live, page) == "gui":
        _bench(lease).person_at = lease.clock()
    return "claimed"


def _take_over(live, page) -> None:
    """A person has the machine: the hold on record is over with the work asked for under it, and the drives are the person's as they stand. What the disk
    did not take is told to their page and does not keep them from it."""
    with _RELEASE:
        before = live.idle.hold_id
        try:
            holding.take_over(holding.record_path(), who(live, page) or "from the playground")
        except (OSError, ValueError) as e:
            live._out({"type": "error", "to": page, "message": f"Take control: not all of it is on record: {e}"})
        live.idle.saw_hold(None)
        bench = _bench(live.lease)
        bench.unread, bench.taken_over = False, True
    if before is not None:
        _end_under(live, before, "a person took the machine over")


def person_drives(live, page) -> None:
    """`page` claims or commands the machine: from a person's, that ends a hold that ran out as `claim.take` ends a live one. Its keeper would have the
    bench back within a beat, under the person's hands."""
    if role(live, page) != "gui":
        return
    _bench(live.lease).person_at = live.lease.clock()
    if holding.ran_out(holding.record_path()):
        _take_over(live, page)


def person_leads(live) -> bool:
    """A person who took the machine over still has it: a person's page leads (theirs under whatever number, after a reload or a hub restart), and its
    claims come. Nobody leading counts for LEASE s after a person's last claim or command: a page whose connection dropped is about to come back."""
    lease = live.lease
    if lease.holder is not None and role(live, lease.holder) != "gui":
        return False
    if lease.clock() - _bench(lease).person_at > LEASE:
        return False
    return _bench(lease).taken_over or holding.person_has(holding.record_path())


def _lapsed(lease: Lease) -> bool:
    return lease.clock() - lease.last > LEASE


def leads(live, msg: dict, page, policy, strict: bool | None = None) -> bool:
    """Whether `page` may send this now: a free verb, or the lease nobody's (this page takes it) or this page's; a lapsed one too when not strict, or
    for a command that takes none (verbs.unled).
    Whether a command it sent earlier may still run is `check_run`'s to say."""
    lease = live.lease
    if held_refusal(live, msg, names_hold(live, page), policy):
        return False
    if policy.key(msg) in policy.free or lease is None or lease.holder in (None, page):
        return True
    strict = STRICT_TAKEOVER if strict is None else strict
    return (not strict or verbs.unled(msg)) and _lapsed(lease)


def held_refusal(live, msg: dict, named: str | None, policy) -> str | None:
    """Why a connection that names the hold `named` (`names_hold`) may not send this because somebody else holds the bench, or because a person took
    over from its hold, or that hold is narrower than the verb (its scope), or None. The holder's own command is noted as its latest use."""
    free = policy.key(msg) in policy.free
    if live.lease is None or (free and not named):
        return None
    now = holding.clock()
    try:
        if not free and (why := holding.taken_over(holding.record_path(), named)):
            return why
        hold = holding.read(holding.record_path(), now)
    except (OSError, ValueError, TypeError) as e:
        if free:
            return None
        return f"{msg.get('type')}: the hold record cannot be read ({type(e).__name__}: {e}): nobody is let in past an unknown holder"
    if hold is None:
        return None
    if named != hold.id:
        return None if free else f"{msg.get('type')}: {holding.refusal(hold, now)}"
    if why := holding.scope_refusal(
        hold, verbs.find(msg)
    ):  # (a refusal is an answer: the holder's trial goes on, with what it was told; `outside_scope` is its code)
        return why
    if not free:  # (a read or a stop is not the holder using the bench: only its commands keep an idle hold alive)
        _bench(live.lease).used = (hold.id, now)
    return None


def gives_lease(live, msg: dict, page) -> bool:
    """Whether `page`'s admitted command makes the lease the page's, or renews it: all do but one that takes none (verbs.unled) from a page without it."""
    return not verbs.unled(msg) or (live.lease is not None and live.lease.holder == page)


def _supersedes(msg: dict) -> str:
    """ "mode idle" or "release" for a command that ends what the starts before it would begin (the host holds; the drives are let go); "" for any other."""
    if (msg["type"], msg.get("mode")) == ("mode", "idle"):
        return "mode idle"
    return "release" if (msg["type"], msg.get("action")) == ("power", "release") else ""


def stamp(live, msg: dict, page, epoch: int | None = None) -> None:
    """`page`'s command, admitted at the Stop count `epoch`, goes to the queue: the lease is the page's from now (`gives_lease`), the starts a `mode idle`
    or a Release supersedes are over, and the command gets its Work: whose it is and under which bench hold (its page may be gone when it is asked).
    Nothing but a Stop ends the Work of a free verb, or of a command that starts nothing and only ends something (verbs.only_ends). The hub gives the
    page the lease only once the session has answered, and the command thread may be at the command before that."""
    drives = msg["type"] in live.policy.drives and msg["type"] != "power"  # (an Enable or a Release is not a start)
    msg[WORK] = work = Work(live.stops, epoch, page, names_hold(live, page), start=drives)
    if live.lease is None:
        return
    free = live.policy.key(msg) in live.policy.free
    if not free and gives_lease(live, msg, page):
        _takes(live, page)
        live.lease.take(page, msg)
    if why := _supersedes(msg):
        _end(live, lambda w: w.start, f"superseded by {why}")
    if not (free or verbs.only_ends(msg)):
        begin(live, work)


def check_run(live, msg: dict, page, policy) -> None:
    """Refused: why a command taken off the queue is not run. Its Work is over, its page left since it was sent (`stamp`), or somebody else holds the
    bench. One that starts nothing and only ends something (verbs.only_ends) is refused only while another page leads or somebody else holds the bench;
    a Stop always runs."""
    if policy.key(msg) in verbs.stop_now_keys():
        return
    live.work.check()
    if (lease := live.lease) is None or policy.key(msg) in policy.free:
        return
    holder = None if verbs.unled(msg) and _lapsed(lease) else lease.holder
    if (holder not in (None, page)) if verbs.only_ends(msg) else holder != page:
        how = "it left before this ran" if holder is None else "another page took the lease after this was sent"
        raise Refused(f"{msg['type']}: not run: page #{page} no longer leads: {how}")
    if why := held_refusal(live, msg, live.work.hold, policy):
        raise Refused(why)


def admit_hold(live, msg: dict, page) -> str | None:
    """`hold`, `hold.renew`, `hold.release` of the connection's own hold: None when done (the holder is answered), else why not."""
    lease, action, hid = live.lease, msg.get("action"), names_hold(live, page)
    if not hid:
        return "hold: this connection names no hold (it connects with ?hold=<id>: `jobdesk real` does)"
    ttl = float(msg.get("ttl_s") or holding.TTL_S)
    try:
        path, data = holding.record_path(), None
        if why := holding.taken_over(path, hid):
            return why
        if action == "release":
            holding.release(path, hid)
        elif action == "renew":
            used = _bench(lease).used
            data = holding.renew(path, hid, ttl_s=ttl, used=used[1] if used and used[0] == hid else None)
        elif person_leads(live):
            return (
                f"person_has_control: a person ({who(live, lease.holder) or 'from the playground'}) took the machine over and has it still: "
                f"the bench is free {LEASE:.0f} s after their page is closed or hidden"
            )
        else:
            name = str(msg.get("who") or who(live, page) or "agent")[:WHO_MAX]
            data = holding.take(
                path, hid, name, str(msg["why"])[:WHY_MAX], ttl_s=ttl, scope=str(msg.get("scope") or holding.FULL)
            )
            _bench(lease).taken_over = False
            _bench(lease).takes += int(hid != live.idle.hold_id)  # (else its own, renewed)
    except (holding.Held, OSError, ValueError, TypeError) as e:
        return f"hold: {e}"
    shown = data.public(holding.clock()) if data else None
    live._out({"type": "hold", "action": action, "to": page, "id": msg.get("id"), "ok": True, "data": shown})
    return None


def holder(live) -> str | None:
    """Who has the machine now: the bench hold's holder, else the page whose lease is live (it lapses LEASE s after its last command); None: nobody."""
    try:
        hold = holding.read(holding.record_path())
    except (OSError, ValueError, TypeError) as e:
        return f"the hold record cannot be read ({type(e).__name__}): an unknown holder is not a free bench"
    if hold:
        return f"the bench is held by {hold.who} ({hold.why})"
    lease = live.lease
    if lease is None or lease.holder is None or _lapsed(lease):
        return None
    name = who(live, lease.holder)
    return f"page #{lease.holder}{f' ({name})' if name else ''} has control"


RAN_OUT = "a hold on the bench ran out with its holder gone or silent: `park` parks it, `power release` lets it go"  # the idle park's pin (#953)


def _hold_ended(live, before: str, now: str | None, ran_out: bool) -> None:
    """The watchdog's pass on a hold on the bench, `before`, that has ended (`now`: the next one, None: none; `ran_out`: with its holder gone or
    silent): what was asked for under it ends, and the drives hold."""
    how = "ran out" if ran_out else "was let go" if now is None else "went to the next holder"
    why = f"the hold on the bench {how}"
    # (before the hold: a start installed ahead of its end is a running motion)
    _end_under(live, before, why)
    if not ran_out:
        s = live.snapshot()[0]
        with s.runner.lock:
            if now is not None and names_hold(live, live.started_by) == now:  # (the next holder's own start is in)
                return
            ran = s.host.mode
            cut(s.host, why)
        live.hold(ends=ran)
        return
    live.idle.pin(RAN_OUT)
    live.hold(
        "the hold on the bench ran out with its holder gone or silent: the drives stay enabled where they stand until someone releases them"
    )


def watch_hold(live) -> None:
    """One pass of the watchdog: a hold on the bench that ends ends the work asked for under it and stops the running motion, and the drives hold where they
    stand; none is released here. Let go on purpose (its record is gone), or with the next holder there, it is the end of work and the idle park takes it
    from there (host/served/idlepark.py); run out with its holder gone or silent (its record is still there) it is a fault (#953), and the machine does
    not park by itself."""
    if live.lease is None:
        return
    if not _RELEASE.acquire(blocking=False):
        return  # a takeover is under way: the next pass sees it whole (#1451)
    bench = _bench(live.lease)
    try:
        try:
            before = live.idle.hold_id  # (kept on disk: a holder that vanished while the hub was down is seen as one)
            try:
                hold = holding.read(holding.record_path())
                now = hold.id if hold else None
                ran_out = before is not None and now is None and holding.ran_out(holding.record_path())
            except (OSError, ValueError, TypeError) as e:
                if not bench.unread:
                    bench.unread = True
                    live._out(
                        {"type": "error", "message": f"who holds the bench is unknown, so everybody is refused: {e}"}
                    )
                return
            bench.unread = False
            live.idle.saw_hold(now)  # (under the lock: said after a takeover it would put the ended hold back)
        finally:
            _RELEASE.release()
        if now not in (None, before):  # the last one's running out is no longer what holds the machine (#1171)
            live.idle.lift(RAN_OUT)
        if before is None or before == now:
            return
        _hold_ended(live, before, now, ran_out)
    except Exception as e:  # noqa: BLE001 told, and the watchdog goes on: the drives stay held in place, which is safe
        live._out({"type": "error", "message": f"the end of a hold: {type(e).__name__}: {e}"})


def not_leading(live, msg: dict) -> str:
    if live.lease.holder is None:  # (only a hold refuses with nobody leading)
        return f"{msg.get('type')}: the bench is held by another"
    h = live.lease.holder
    w = who(live, h)
    return f"{msg.get('type')}: page #{h}{f' ({w})' if w else ''} has control: claim to take it when it lapses"


def driver(live):
    """frame.driver: the page that holds the lease (None: nobody)."""
    lease = live.lease
    return None if lease is None else lease.holder


def lease_frame(live) -> dict:
    """frame.lease: {holder, who, ttl, held} (ttl: s until it lapses; None values with no holder; held: the watchdog's last pass saw a hold on the
    bench, or a record of one it could not read, so whoever leads, a connection that does not name it is refused (`held_refusal`) and only `claim.take` ends it)."""
    lease = live.lease
    held = live.idle.hold_id is not None or (lease is not None and _bench(lease).unread)
    if lease is None or lease.holder is None:
        return {"holder": None, "who": None, "ttl": None, "held": held}
    return {
        "holder": lease.holder,
        "who": who(live, lease.holder),
        "ttl": round(max(0.0, LEASE - (lease.clock() - lease.last)), 2),
        "held": held,
    }
