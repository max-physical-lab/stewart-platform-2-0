"""One lease model for the sim and the real machine: who drives, who each connection is, what only a person may do.

hwc.serve.lease holds the lease (holder, last); this module is the rules both sessions apply on top of it, on the session's side:
1. nobody holds it: any page's first lease command is taken, and the hub gives that page the lease;
2. another page holds it and is live (its last taken command < LEASE s ago): refused (hwc's words, or ours naming page and who);
3. a lapsed lease is taken over by `claim` (strict: STRICT_TAKEOVER) — a plain command does not take it;
4. Stop and a script's Stop are every page's on every kind (the verb table's `free`);
5. a page that closes lets it go (hwc).
`claim.take`: a person's two-step takeover from the playground, `Lease.hand` — taken only from a GUI connection.
A connection is "gui" only when it says so (`?role=gui`) AND its Origin header is this server's own or a sibling hub's (hwc.serve.access
Allow.own: the playground switches hubs without loading again; a browser always sends one; host.client sends none): anything else is "agent". The threat model is misuse and unconsented automation, not a forged browser.
`who` (≤ 40 chars) is what a claim calls itself: shown, never trusted.
Above the lease is the hold (host/session/holding.py), who has the bench for a whole window: while one is live, only connections that name it
(`?hold=<id>`) send what the lease governs; free verbs stay everybody's and a person's `claim.take` ends it. `hold` takes it, `hold.renew`
carries it on, `hold.release` or running out ends it, and the drives are then released unless the machine is faulted (`watch_hold`). A hold has a scope
(`hold` with `scope`, holding.Hold.scope): a `motion` one admits its connections the verbs of that scope only (the verb table's `scope`: the motion, observe and
routine verbs; not power off, flash, calibration, zero, restore, inject) and refuses the rest in the verb's own refusal shape, so a trial's refused verb is a
result. No hold: nothing changes."""

from __future__ import annotations

import time
import weakref
from typing import Any

from hwc.serve.access import ALLOW
from hwc.serve.lease import LEASE, Lease

from host.contract import verbs
from host.session import holding

LEASE_RENEW_S = LEASE / 5  # s between a driving client's claims (hello.leaseRenewS)
STRICT_TAKEOVER = True  # a lapsed lease is taken by a claim only (the playground claims)
WHO_MAX = 40
WHY_MAX = 120
_PAGES: weakref.WeakKeyDictionary = weakref.WeakKeyDictionary()  # Lease -> {page: {"role", "who"}} (hwc's Config.lease is built by hwc)
_LAST_WHO: weakref.WeakKeyDictionary = (
    weakref.WeakKeyDictionary()
)  # Lease -> the `who` of its latest claim: it outlives its page (a flow of one connection per step)
_USED: weakref.WeakKeyDictionary = weakref.WeakKeyDictionary()  # Lease -> (hold id, when its holder last sent a command)
_HELD: weakref.WeakKeyDictionary = weakref.WeakKeyDictionary()  # Lease -> the hold id the watchdog last saw live
_LETGO: weakref.WeakKeyDictionary = weakref.WeakKeyDictionary()  # Lease -> the hold id its holder let go on purpose (`hold.release`)
CLAIM_HOLD_S = 120.0  # s after the last taken command during which the deploy gate holds a real restart (hw-console#14): a multi-step flow has gaps


def claim_info(live) -> dict | None:
    """/api/deploy `claim`: who last drove the machine and how long ago {who, idle_s, ttl_s} (hwc's gate refuses a restart while idle_s < ttl_s,
    drives on or off); None before any command was taken. The lease is let go when its page leaves, but its `last` stays, so a bench flow that
    opens one connection per step still shows between its steps. A live hold on the bench is the claim whatever was last driven: the holder's window
    has gaps far longer than CLAIM_HOLD_S, and it survives a hub restart (an unreadable record counts as no hold, as the gate counts the unknown)."""
    now = time.time()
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


def on_page(lease: Lease):
    """hwc Config.on_page for this lease: a page joined (its request) or left (None)."""

    def seen(page: int, request: Any) -> None:
        pages = _PAGES.setdefault(lease, {})
        if request is None:
            pages.pop(page, None)
            return
        own = request.app[ALLOW].own(request)
        role = "gui" if request.query.get("role") == "gui" and own else "agent"
        pages[page] = {"role": role, "who": None, "hold": request.query.get("hold")}

    return seen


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


def admit_claim(live, msg: dict, page) -> str:
    """A claim (taken: "claimed", the hub then gives the page the lease) or `claim.take` (a GUI's: the lease is handed over now)."""
    w = msg.get("who")
    lease = live.lease
    if isinstance(w, str) and lease is not None:
        _PAGES.setdefault(lease, {}).setdefault(page, {"role": "agent"})["who"] = w[:WHO_MAX]
        _LAST_WHO[lease] = w[:WHO_MAX]
    if msg.get("action") == "take" and lease is not None:
        holding.release(holding.record_path())  # a person takes over: the hold is over, and the drives are the person's as they stand
        _HELD.pop(lease, None)
        lease.hand(page)
    return "claimed"


def leads(live, msg: dict, page, policy, strict: bool | None = None) -> bool:
    """Whether `page` may send this now: a free verb, or the lease nobody's or this page's; a lapsed one (not strict) too."""
    lease = live.lease
    if held_refusal(live, msg, page, policy):
        return False
    if policy.key(msg) in policy.free or lease is None or lease.holder in (None, page):
        return True
    return not (STRICT_TAKEOVER if strict is None else strict) and lease.clock() - lease.last > LEASE


def held_refusal(live, msg: dict, page, policy) -> str | None:
    """Why `page` may not send this because somebody else holds the bench, or the hold it names is narrower than the verb (its scope), or None.
    The holder's own command is noted as its latest use."""
    free = policy.key(msg) in policy.free
    if live.lease is None or (free and not _info(live.lease, page).get("hold")):
        return None
    now = time.time()
    try:
        hold = holding.read(holding.record_path(), now)
    except (OSError, ValueError, TypeError) as e:
        if free:
            return None
        return f"{msg.get('type')}: the hold record cannot be read ({type(e).__name__}: {e}): nobody is let in past an unknown holder"
    if hold is None:
        return None
    if _info(live.lease, page).get("hold") != hold.id:
        return None if free else f"{msg.get('type')}: {holding.refusal(hold, now)}"
    if why := holding.scope_refusal(
        hold, verbs.find(msg)
    ):  # (a refusal is an answer: the holder's trial goes on, with what it was told; `outside_scope` is its code)
        return why
    if not free:  # (a read or a stop is not the holder using the bench: only its commands keep an idle hold alive)
        _USED[live.lease] = (hold.id, now)
    return None


def admit_hold(live, msg: dict, page) -> str | None:
    """`hold`, `hold.renew`, `hold.release` of the connection's own hold: None when done (the holder is answered), else why not."""
    lease, action = live.lease, msg.get("action")
    hid = _info(lease, page).get("hold")
    if not hid:
        return "hold: this connection names no hold (it connects with ?hold=<id>: `jobdesk real` does)"
    ttl = float(msg.get("ttl_s") or holding.TTL_S)
    try:
        path, data = holding.record_path(), None
        if action == "release":
            holding.release(path, hid)
            _LETGO[lease] = hid  # (a deliberate let-go: the drives may follow it; a hold that merely ran out may not, #953)
        elif action == "renew":
            used = _USED.get(lease)
            data = holding.renew(path, hid, ttl_s=ttl, used=used[1] if used and used[0] == hid else None)
        else:
            name = str(msg.get("who") or who(live, page) or "agent")[:WHO_MAX]
            data = holding.take(path, hid, name, str(msg["why"])[:WHY_MAX], ttl_s=ttl, scope=str(msg.get("scope") or holding.FULL))
    except (holding.Held, OSError, ValueError, TypeError) as e:
        return f"hold: {e}"
    shown = data.public(time.time()) if data else None
    live._out({"type": "hold", "action": action, "to": page, "id": msg.get("id"), "ok": True, "data": shown})
    return None


def watch_hold(live) -> None:
    """One pass of the watchdog: a hold its holder let go on purpose releases the drives with it; one that ran out (the holder gone or silent) is a fault, not a
    release (#953): the drives stay enabled where they stand, the running motion ends, and they are let go only when someone says so."""
    lease = live.lease
    if lease is None:
        return
    try:
        hold = holding.read(holding.record_path())
        now = hold.id if hold else None
        before = _HELD.get(lease)
        if now is None:
            _HELD.pop(lease, None)
        else:
            _HELD[lease] = now
        if before is None or before == now:
            return
        from host.session import powerverb  # lazy: the power handler's imports lead back here

        if _LETGO.pop(lease, None) != before:
            live.hold("the hold on the bench ran out with its holder gone or silent: the drives stay enabled where they stand until someone releases them")
            return
        if (
            fault := live.snapshot()[0].machine.status().fault
        ):  # a fault holds power where it stands, whoever lets the bench go (#998): only a `power release` lets them go
            live.hold(
                f"the hold on the bench ended while the machine is faulted ({fault}): the drives stay enabled where they stand until someone releases them"
            )
            return
        live.hold("the hold on the bench ended: releasing the drives")
        powerverb.power(live, {"type": "power", "action": "release"})
    except Exception as e:  # noqa: BLE001 told, and the watchdog goes on: the drives stay held in place, which is safe
        if "not while" not in str(e):  # (the drives were off already)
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
    """frame.lease: {holder, who, ttl} (ttl: s until it lapses; None values with no holder)."""
    lease = live.lease
    if lease is None or lease.holder is None:
        return {"holder": None, "who": None, "ttl": None}
    return {"holder": lease.holder, "who": who(live, lease.holder), "ttl": round(max(0.0, LEASE - (lease.clock() - lease.last)), 2)}
