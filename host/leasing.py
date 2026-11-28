"""One lease model for the sim and the real machine (04 §7.5, 12 §3.1): who drives, who each connection is, what only a person may do.

hwc.serve.lease holds the lease (holder, last); this module is the rules both sessions apply on top of it, on the session's side:
1. nobody holds it: any page's first lease command is taken, and the hub gives that page the lease;
2. another page holds it and is live (its last taken command < LEASE s ago): refused (hwc's words, or ours naming page and who);
3. a lapsed lease is taken over by `claim` (strict: STRICT_TAKEOVER) — a plain command does not take it;
4. Stop and a script's Stop are every page's on every kind (the verb table's `free`);
5. a page that closes lets it go (hwc).
`claim.take` (U2): a person's two-step takeover from the playground, `Lease.hand` — taken only from a GUI connection.
A connection is "gui" only when it says so (`?role=gui`) AND its Origin header is this server's own (a browser always sends one;
host.client sends none): anything else is "agent". The threat model is misuse and unconsented automation, not a forged browser.
`who` (≤ 40 chars) is what a claim calls itself: shown, never trusted."""

from __future__ import annotations

import weakref
from typing import Any

from hwc.serve.lease import LEASE, Lease

from . import verbs

LEASE_RENEW_S = LEASE / 5  # s between a driving client's claims (hello.leaseRenewS)
STRICT_TAKEOVER = False  # P1.3: False (a lapsed lease goes to any page's next command, as before); P1.6 makes it True (D10)
WHO_MAX = 40
_PAGES: weakref.WeakKeyDictionary = weakref.WeakKeyDictionary()  # Lease -> {page: {"role", "who"}} (hwc's Config.lease is built by hwc: D16)


def _info(lease: Lease | None, page) -> dict:
    return {} if lease is None else _PAGES.setdefault(lease, {}).get(page, {})


def on_page(lease: Lease):
    """hwc Config.on_page for this lease: a page joined (its request) or left (None)."""
    def seen(page: int, request: Any) -> None:
        pages = _PAGES.setdefault(lease, {})
        if request is None:
            pages.pop(page, None)
            return
        origin = request.headers.get("Origin")
        own = origin is not None and origin.split("://", 1)[-1] == request.host
        pages[page] = {"role": "gui" if request.query.get("role") == "gui" and own else "agent", "who": None}
    return seen


def role(live, page) -> str:
    """"gui" or "agent" (a page this module never saw: an agent)."""
    return _info(getattr(live, "lease", None), page).get("role", "agent")


def who(live, page) -> str | None:
    return _info(getattr(live, "lease", None), page).get("who")


def gui_refusal(live, msg: dict, page) -> str | None:
    """Why a non-GUI connection may not send this (12 §1 gui_only; U2, U3), or None. Also: force needs the hand on the plate."""
    v = verbs.find(msg)
    if v is None:
        return None
    gui = role(live, page) == "gui"
    if "*" in v.gui_only and not gui:
        return f"{v.action or v.type}_gui_only: {v.name} is a person's, from the playground (not an agent's)"
    if msg.get("force") is True and msg.get("hand_on_plate") is not True:
        return "needs_force_confirm: a forced release needs hand_on_plate: true (the playground's checkbox)"
    if not gui and any(k in msg for k in v.gui_only):
        return "force_human_only: only the user, from the playground, may force a release (an agent's release is guarded)"
    return None


def admit_claim(live, msg: dict, page) -> str:
    """A claim (taken: "claimed", the hub then gives the page the lease) or `claim.take` (a GUI's: the lease is handed over now)."""
    w = msg.get("who")
    lease = getattr(live, "lease", None)
    if isinstance(w, str) and lease is not None:
        _PAGES.setdefault(lease, {}).setdefault(page, {"role": "agent"})["who"] = w[:WHO_MAX]
    if msg.get("action") == "take" and lease is not None:
        lease.hand(page)
    return "claimed"


def leads(live, msg: dict, page, policy, strict: bool | None = None) -> bool:
    """Whether `page` may send this now: a free verb, or the lease nobody's or this page's; a lapsed one (not strict) too."""
    lease = getattr(live, "lease", None)  # (a session without a hub: a test's)
    if policy.key(msg) in policy.free or lease is None or lease.holder in (None, page):
        return True
    return not (STRICT_TAKEOVER if strict is None else strict) and lease.clock() - lease.last > LEASE


def not_leading(live, msg: dict) -> str:
    h = live.lease.holder
    w = who(live, h)
    return f"{msg.get('type')}: page #{h}{f' ({w})' if w else ''} has control: claim to take it when it lapses"


def driver(live):
    """frame.driver: the page that holds the lease (None: nobody)."""
    lease = getattr(live, "lease", None)
    return None if lease is None else lease.holder


def lease_frame(live) -> dict:
    """frame.lease: {holder, who, ttl} (ttl: s until it lapses; None values with no holder)."""
    lease = getattr(live, "lease", None)
    if lease is None or lease.holder is None:
        return {"holder": None, "who": None, "ttl": None}
    return {"holder": lease.holder, "who": who(live, lease.holder), "ttl": round(max(0.0, LEASE - (lease.clock() - lease.last)), 2)}
