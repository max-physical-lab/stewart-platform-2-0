"""One lease model for the sim and the real machine: who drives, who each connection is, what only a person may do.

hwc.serve.lease holds the lease (holder, last); this module is the rules both sessions apply on top of it, on the session's side:
1. nobody holds it: any page's first lease command is taken, and the hub gives that page the lease;
2. another page holds it and is live (its last taken command < LEASE s ago): refused (hwc's words, or ours naming page and who);
3. a lapsed lease is taken over by `claim` (strict: STRICT_TAKEOVER) — a plain command does not take it;
4. Stop and a script's Stop are every page's on every kind (the verb table's `free`);
5. a page that closes lets it go (hwc);
6. a command that waited in the queue runs only if the page that sent it has held the lease ever since (`stamp`, `run_refusal`): a lease nobody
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
from typing import Any

from hwc.serve.access import ALLOW
from hwc.serve.lease import LEASE, Lease

from host.base.refused import HOLD_ENDED
from host.contract import verbs
from host.session import holding
from host.session.basicmodes import cut

LEASE_RENEW_S = LEASE / 5  # s between a driving client's claims (hello.leaseRenewS)
STRICT_TAKEOVER = True  # a lapsed lease is taken by a claim only (the playground claims)
WHO_MAX = 40
WHY_MAX = 120
_PAGES: weakref.WeakKeyDictionary = (
    weakref.WeakKeyDictionary()
)  # Lease -> {page: {"role", "who"}} (hwc's Config.lease is built by hwc)
_TERMS: weakref.WeakKeyDictionary = (
    weakref.WeakKeyDictionary()
)  # Lease -> how many times a page took it from its holder: a page that gets it back has it in another term
SENT = "_sent_under"  # on a command in the queue: (the term, the bench hold its page names) it was sent under (`stamp`; `run_refusal` takes it off)
_LAST_WHO: weakref.WeakKeyDictionary = (
    weakref.WeakKeyDictionary()
)  # Lease -> the `who` of its latest claim: it outlives its page (a flow of one connection per step)
_USED: weakref.WeakKeyDictionary = (
    weakref.WeakKeyDictionary()
)  # Lease -> (hold id, when its holder last sent a command)
_LETGO: weakref.WeakKeyDictionary = (
    weakref.WeakKeyDictionary()
)  # Lease -> the hold id its holder let go on purpose (`hold.release`)
_IMU_HOLDS: weakref.WeakKeyDictionary = (
    weakref.WeakKeyDictionary()
)  # Lease -> {page: the connection's hold on the ESP's IMU stream (`esp hold`, host/served/realcmd.py)}
_PERSON_AT: weakref.WeakKeyDictionary = (
    weakref.WeakKeyDictionary()
)  # Lease -> when a person's page last claimed or commanded: `last` is an agent's too
_TAKEN_OVER: weakref.WeakSet = weakref.WeakSet()  # the Leases a person took over on, until the next hold is taken: the record says so too, but not one a full disk refused
_UNREAD: weakref.WeakSet = (
    weakref.WeakSet()
)  # the Leases whose hold record the watchdog's last pass could not read: an unknown holder has the bench
CLAIM_HOLD_S = 120.0  # s after the last taken command during which the deploy gate holds a real restart (hw-console#14): a multi-step flow has gaps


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
    return {"who": _LAST_WHO.get(lease), "idle_s": round(lease.clock() - lease.last, 1), "ttl_s": CLAIM_HOLD_S}


def _info(lease: Lease | None, page) -> dict:
    return {} if lease is None else _PAGES.setdefault(lease, {}).get(page, {})


def names_hold(live, page) -> str | None:
    """The bench hold this connection names (`?hold=<id>`), or None."""
    return _info(live.lease, page).get("hold")


def on_page(lease: Lease):
    """hwc Config.on_page for this lease: a page joined (its request) or left (None)."""

    def seen(page: int, request: Any) -> None:
        pages = _PAGES.setdefault(lease, {})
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


# A deliberate end of the bench hold is one step for the watchdog: the record's end and what says it was on purpose (admit_hold's let-go mark,
# _take_over's: the idle park told no hold is seen) are taken under this lock, and watch_hold reads the record and the mark under it
# too, so no pass sees a hold ended on purpose as one that ran out, the #953 fault (#1451). The watchdog never waits on it: a pass that finds it
# taken skips, and the next pass sees the end whole. Only these reads and writes are under it (no `live.hold`).
_RELEASE = threading.Lock()


def admit_claim(live, msg: dict, page) -> str:
    """A claim (taken: "claimed", the hub then gives the page the lease) or `claim.take` (a GUI's: the lease is handed over now)."""
    w = msg.get("who")
    lease = live.lease
    if isinstance(w, str) and lease is not None:
        _PAGES.setdefault(lease, {}).setdefault(page, {"role": "agent"})["who"] = w[:WHO_MAX]
        _LAST_WHO[lease] = w[:WHO_MAX]
    if lease is not None and lease.holder not in (None, page):
        _TERMS[lease] = _TERMS.get(lease, 0) + 1
        if (start := live.planning) is not None:
            start.cancel(
                "another page took the lease"
            )  # (for good: the holder may get the lease back before the install)
    if msg.get("action") == "take" and lease is not None:
        _take_over(live, page)
        lease.hand(page)
    elif lease is not None and lease.holder != page:  # (a renewal is the page's timer's, not a person's)
        person_drives(live, page)
    if lease is not None and role(live, page) == "gui":
        _PERSON_AT[lease] = lease.clock()
    return "claimed"


def _take_over(live, page) -> None:
    """A person has the machine: the hold on record is over, and the drives are the person's as they stand. What the disk did not take is told to their
    page and does not keep them from it."""
    with _RELEASE:
        try:
            holding.take_over(holding.record_path(), who(live, page) or "from the playground")
        except (OSError, ValueError) as e:
            live._out({"type": "error", "to": page, "message": f"Take control: not all of it is on record: {e}"})
        live.idle.saw_hold(None)
        _UNREAD.discard(live.lease)
        _TAKEN_OVER.add(live.lease)


def person_drives(live, page) -> None:
    """`page` claims or commands the machine: from a person's, that ends a hold that ran out as `claim.take` ends a live one. Its keeper would have the
    bench back within a beat, under the person's hands."""
    if role(live, page) != "gui":
        return
    _PERSON_AT[live.lease] = live.lease.clock()
    if holding.ran_out(holding.record_path()):
        _take_over(live, page)


def person_leads(live) -> bool:
    """A person who took the machine over still has it: a person's page leads (theirs under whatever number, after a reload or a hub restart), and its
    claims come. Nobody leading counts for LEASE s after a person's last claim or command: a page whose connection dropped is about to come back."""
    lease = live.lease
    if lease.holder is not None and role(live, lease.holder) != "gui":
        return False
    if lease.clock() - _PERSON_AT.get(lease, -math.inf) > LEASE:
        return False
    return lease in _TAKEN_OVER or holding.person_has(holding.record_path())


def _lapsed(lease: Lease) -> bool:
    return lease.clock() - lease.last > LEASE


def leads(live, msg: dict, page, policy, strict: bool | None = None) -> bool:
    """Whether `page` may send this now: a free verb, or the lease nobody's (this page takes it) or this page's; a lapsed one too when not strict, or
    for a command that takes none (verbs.unled).
    Whether a command it sent earlier may still run is `run_refusal`'s to say."""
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
        _USED[live.lease] = (hold.id, now)
    return None


def gives_lease(live, msg: dict, page) -> bool:
    """Whether `page`'s admitted command makes the lease the page's, or renews it: all do but one that takes none (verbs.unled) from a page without it."""
    return not verbs.unled(msg) or (live.lease is not None and live.lease.holder == page)


def stamp(live, msg: dict, page) -> None:
    """`page`'s admitted command goes to the queue: the lease is the page's from now (`gives_lease`), and the command says in which term it was sent and under
    which bench hold (its page may be gone when it is asked). The hub gives the page the lease only once the session has answered, and the command
    thread may be at the command before that."""
    if live.lease is not None:
        if gives_lease(live, msg, page):
            live.lease.take(page, msg)
        msg[SENT] = _TERMS.get(live.lease, 0), names_hold(live, page)


def run_refusal(live, msg: dict, page, policy) -> str | None:
    """Why a command taken off the queue is not run, or None: its page left, or another page took the lease, since it was sent (`stamp`), or somebody
    else holds the bench. One that starts nothing and only ends something (verbs.only_ends) is refused only while another page leads or somebody
    else holds the bench; a free verb (Stop) always runs."""
    (term, named), lease = msg.pop(SENT, (None, None)), live.lease
    if lease is None or policy.key(msg) in policy.free:
        return None
    taken, holder = term != _TERMS.get(lease, 0), lease.holder
    if verbs.unled(msg) and _lapsed(lease):
        holder = None
    if (holder not in (None, page)) if verbs.only_ends(msg) else (taken or holder != page):
        how = "another page took the lease after this was sent" if taken else "it left before this ran"
        return f"{msg['type']}: not run: page #{page} no longer leads: {how}"
    return held_refusal(live, msg, named, policy)


def let_go(lease: Lease, hid: str) -> None:
    """The holder let its hold `hid` go on purpose (`hold.release`): the end of work. A hold that merely ran out is a fault (#953)."""
    _LETGO[lease] = hid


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
            with _RELEASE:
                holding.release(path, hid)
                let_go(lease, hid)
        elif action == "renew":
            used = _USED.get(lease)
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
            _TAKEN_OVER.discard(lease)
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


def _end_start(live, now: str | None, why: str) -> None:
    """The start under way ends with the bench hold it was sent under (`why`): what it certifies is not installed (certify.Watch: a move, a script, a
    stream or a trial alike). Not when the page that leads names the hold on the bench now (`now`): that start is the new holder's."""
    start = live.planning
    if start is None or start.stopped or (now is not None and names_hold(live, live.lease.holder) == now):
        return
    start.cancel(why, HOLD_ENDED)


def watch_hold(live) -> None:
    """One pass of the watchdog: a hold on the bench that ends stops the running motion and the start under way, and the drives hold where they stand; none is released here. Let go on
    purpose, it is the end of work and the idle park takes it from there (host/served/idlepark.py); run out with its holder gone or silent it is a fault (#953),
    and the machine does not park by itself."""
    lease = live.lease
    if lease is None:
        return
    if not _RELEASE.acquire(blocking=False):
        return  # a release is under way: the next pass sees it whole (#1451)
    try:
        try:
            try:
                hold = holding.read(holding.record_path())
            except (OSError, ValueError, TypeError) as e:
                if lease not in _UNREAD:
                    _UNREAD.add(lease)
                    live._out(
                        {"type": "error", "message": f"who holds the bench is unknown, so everybody is refused: {e}"}
                    )
                return
            _UNREAD.discard(lease)
            now = hold.id if hold else None
            before = live.idle.hold_id  # (kept on disk: a holder that vanished while the hub was down is seen as one)
            let_go_on_purpose = before is not None and before != now and _LETGO.pop(lease, None) == before
            live.idle.saw_hold(now)  # (under the lock: said after a takeover it would put the ended hold back)
        finally:
            _RELEASE.release()
        if (
            before is None and now is not None
        ):  # a new holder has the machine: the last one's running out is no longer what holds it (#1171)
            live.idle.lift(RAN_OUT)
        if before is None or before == now:
            return
        # (before the hold: a start installed ahead of the cancel is a running motion, which the hold ends)
        _end_start(
            live,
            now,
            f"the hold on the bench {'was let go' if let_go_on_purpose else 'ran out'} while it was certified",
        )
        if let_go_on_purpose:
            cut(live.snapshot()[0].host, "the hold on the bench was let go")
            live.hold()
            return
        live.idle.pin(RAN_OUT)
        live.hold(
            "the hold on the bench ran out with its holder gone or silent: the drives stay enabled where they stand until someone releases them"
        )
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
    lease, held = live.lease, live.idle.hold_id is not None or live.lease in _UNREAD
    if lease is None or lease.holder is None:
        return {"holder": None, "who": None, "ttl": None, "held": held}
    return {
        "holder": lease.holder,
        "who": who(live, lease.holder),
        "ttl": round(max(0.0, LEASE - (lease.clock() - lease.last)), 2),
        "held": held,
    }
