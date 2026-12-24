"""One verb table: the catalog is host/contract/verbtable.py (its rows, VERBS); this module derives from them what used to be
written out several times — hwc's Policy per kind (host/session/policy.py POLICY / REAL_POLICY), the session's message types (KINDS), what is
taken while the simulation is paused (TAKEN), hello.verbs, and whether a verb exists on this kind (`allowed`).

It also owns the one refusal (`refusal`: hwc's, with the verb row's `widget` and a stable `code`) and the one bounds check on a
message's numbers (`check`: the bounds the row's args declare, published in hello.verbs as `bounds`, so a page never hard-codes them).

hwc keys `drives` and `coalesced` by type, so every row of one type must agree on them (asserted at import). Light on purpose: importing
it loads no simulator and no numpy (tests/test_verbs.py::test_verbs_imports_nothing_heavy)."""

from __future__ import annotations

import functools
import importlib
import re
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

from hwc.serve.inbox import refusal as _hwc_refusal
from hwc.serve.policy import Policy

from host.base.refused import is_int, is_number
from host.base.rigdata import PLATFORM

EMU, REAL = "emu", "real"
ANY_KIND = frozenset({EMU, REAL})  # the machines, each served over a link (host/served/)


def rig_of_hello(hello: dict) -> str:
    """The rig a hub's hello names (hello.machineInfo.rig, host/session/hostframe.py), else the platform."""
    return (hello.get("machineInfo") or {}).get("rig") or hello.get("rig") or PLATFORM


POWER_STATES = ("any", "on", "off", "off-or-stopped", "on-or-stopped")  # a row's machine-state need (Verb.power)
SCOPES = (
    "bench",
    "motion",
)  # what a hold admits, widest first (holding.Hold.scope): `bench` all, `motion` the rows whose scope is `motion` (the motion, observe and routine verbs)
ARG_TYPES = (
    "num",
    "int",
    "bool",
    "str",
    "slug",
    "leg",
    "legs",
    "pose",
    "deg6",
    "ma6",
    "xy",
    "enum",
    "params",
    "json",
    "vec",
    "blob",
)  # blob: a file, sent base64; json: one JSON value (the CLI reads it from a file)
CODE = re.compile(
    r"^([a-z]+(?:_[a-z]+)+): "
)  # a refusal's stable code: "no_device: …", "take_gui_only: …" (underscored, as the hosts write them)


@dataclass(frozen=True)
class Arg:
    name: str
    type: str
    optional: bool = False
    pos: bool = False  # a positional CLI argument (schema order)
    source: str | None = None  # enum: "module:NAME" of the one list it takes its values from (resolved lazily)
    lo: float | None = (
        None  # a numeric bound, inclusive: the message's values must lie in [lo, hi] (check; hello.verbs bounds)
    )
    hi: float | None = None
    default: float | None = (
        None  # a numeric default a page may pre-fill (hello.verbs defaults); the host never fills it in
    )

    def choices(self) -> tuple[str, ...]:
        if self.source is None:
            return ()
        mod, name = self.source.split(":")
        return tuple(getattr(importlib.import_module(mod), name))


@dataclass(frozen=True)
class ClientOpt:
    """An option of a verb's CLI that the client itself acts on and never sends (not waiting for the plan): the row names it
    so `verbs`, `--help` and the table say it (host/client/cli.py adds it to the verb's parser, tests/test_cli_options_listed.py holds the two together)."""

    name: str
    kind: str  # "num" (a value: metavar says its unit) | "str" | "flag"
    help: str
    metavar: str = "S"


def args(spec: str) -> tuple[Arg, ...]:
    """'mode:enum(host.contract.modereg:MODES)@ speed?:num' -> Args: `?` optional, `@` positional, enum(<module:NAME>) its values' source.
    A numeric bound and default follow the type: 'deg:num[-2,2]', 'ma:ma6[100,3000]=1000' (a bound is inclusive; `[`…`]` only)."""
    out = []
    for tok in spec.split():
        name, _, typ = tok.partition(":")
        pos, typ = typ.endswith("@"), typ.rstrip("@")
        typ, eq, dflt = typ.partition("=")
        typ, br, rng = typ.partition("[")
        typ, _, src = typ.partition("(")
        assert typ in ARG_TYPES, tok
        lo, hi = (float(x) for x in rng.rstrip("]").split(",")) if br else (None, None)
        out.append(
            Arg(
                name.rstrip("?"),
                typ,
                name.endswith("?"),
                pos,
                src.rstrip(")") or None,
                lo,
                hi,
                float(dflt) if eq else None,
            )
        )
    return tuple(out)


@dataclass(frozen=True)
class Verb:
    type: str
    action: str | None = None
    kinds: frozenset = ANY_KIND
    lease: str = "lease"  # "free": every page's; "lease": the holder's (or nobody's: the first command takes it)
    urgent: bool = False  # around the queue (hwc Inbox)
    stop_now: bool = False  # a Stop: on its own thread at once, even while the command thread waits on a certification (host/served/reallive.py)
    stop: bool = False  # a stop for the page (hello `stop`): every page may send it and the gate never locks it (DV8); a stop is free and paused-ok
    only_ends: tuple = ()  # it starts nothing, and ends motion, drive power or the use of the machine: ("*",) the whole row, (arg,) when it gives that argument, (arg, values) with those values of it. Such a command outlives its page and its wait (`only_ends` below)
    unled: tuple = ()  # (arg,): given that argument it moves nothing and only says what the hold does next, so it takes no lease: a live one refuses it as ever, a free or lapsed one stays as it is (`unled` below)
    drives: bool = False  # dropped when an urgent one comes after it (type-level)
    coalesced: bool = False  # only a page's latest waits (type-level)
    paused_ok: bool = False  # taken while the simulation is paused (TAKEN)
    power: str = "any"  # the machine state the host needs: any | on | off | off-or-stopped | on-or-stopped (the handler's check; the page's gate reads it)
    pausing: bool = False  # free with on:true only (hwc Policy.pausing)
    observe: bool = False  # only reads: answered off the command thread, so a command holding it delays no reader (host/served/realreads.py)
    route_by_action: bool = False  # a refusal repeats `action` (the page routes by it)
    data: bool = False  # touches only saved or recorded data, never the machine or a simulation (the routines' and the runs' rows): a page playing a recording leaves it open (web/control/gate/gate.js)
    needs_device: bool = False  # an absent machine (no G474 plugged in: host/machine/absent.py) refuses it: the verbs that move or calibrate
    args: tuple = ()
    client_opts: tuple = ()  # ClientOpt: the CLI's own options (never in the message)
    widget: str | None = None  # the playground control's id; its data-verb is "type.action"
    cli: str | None = None  # host.client usage; None: not exposed (cli_why says why)
    cli_why: str = ""
    gui_only: tuple = ()  # argument names only a GUI connection may send ("*": the whole row)
    # (enum arg, its value, arg, default, unless): a pre-fill that holds for one value of an enum arg (mode balance: secs), where the message has no `unless`
    value_defaults: tuple = ()
    open_args: bool = False  # the message's fields beyond its declared args are the world's (a sim kind's fields, host/world/kinds.py): the page passes them as given
    scope: str = "motion"  # the narrowest hold scope that admits it (SCOPES): `bench` for what powers down, flashes, calibrates, zeroes, restores or injects (verbtable.BENCH_ONLY)
    summary: str = ""

    def __post_init__(self) -> None:
        assert self.scope in SCOPES, f"{self.name}: scope {self.scope!r}"
        assert self.power in POWER_STATES, f"{self.type}.{self.action}: power {self.power!r}"
        assert not self.stop or (self.lease == "free" and self.paused_ok), (
            f"{self.type}.{self.action}: a stop is free and taken paused"
        )
        assert not self.only_ends or (
            self.lease == "lease" and (self.only_ends == ("*",) or self.only_ends[0] in {a.name for a in self.args})
        ), f"{self.name}: only_ends is a leased row's ({self.only_ends!r}: '*', or one of its arguments and its values)"
        assert not self.unled or (self.lease == "lease" and set(self.unled) <= {a.name for a in self.args}), (
            f"{self.name}: unled is a leased row's ({self.unled!r}: its arguments)"
        )
        assert not self.observe or (self.lease == "free" and not (self.drives or self.stop or self.urgent)), (
            f"{self.name}: a read is free and moves nothing"
        )
        assert not self.data or (
            self.lease == "free" and self.power == "any" and self.paused_ok and not (self.drives or self.needs_device)
        ), f"{self.name}: a data row is free, any state, paused-ok"

    @property
    def key(self) -> tuple[str, str | None]:
        return self.type, self.action

    @property
    def name(self) -> str:
        return self.type if self.action is None else f"{self.type}.{self.action}"


_TABLE: tuple[Verb, ...] | None = None  # verbtable.py's VERBS, registered by verbtable at its import (below)


def register_rows(table: tuple[Verb, ...]) -> None:
    """Sets the table rows() reads: called once by host/contract/verbtable.py after it builds and checks VERBS."""
    global _TABLE
    _TABLE = table


def rows() -> tuple[Verb, ...]:
    """host/contract/verbtable.py's VERBS (host.contract's __init__ imports the table, so it is registered before any row is read)."""
    if _TABLE is None:
        raise RuntimeError("the verb table is not loaded: import host.contract.verbtable")
    return _TABLE


@functools.cache
def _by_key() -> dict:
    return {v.key: v for v in rows()}


@functools.cache
def with_action() -> frozenset[str]:
    return frozenset(v.type for v in rows() if v.action is not None)


def find(msg) -> Verb | None:
    """The row of a command (None: no such type and action)."""
    if not isinstance(msg, dict):
        return None
    kind = msg.get("type")
    if not isinstance(kind, str):  # unhashable: no row (admit refuses it)
        return None
    act = msg.get("action") if kind in with_action() else None
    if not isinstance(act, (str, type(None))):
        return None
    return _by_key().get((kind, act))


def only_ends(msg) -> bool:
    """Whether this command starts nothing and ends motion, drive power or the use of the machine (a stop, or the row's `only_ends`). Losing it
    leaves the machine doing what it was sent to end, so the queue does not refuse it for a page that left (host/session/leasing.py run_refusal)
    or for having waited (host/served/inboxage.py)."""
    v = find(msg)
    if v is None:
        return False
    if v.stop or v.only_ends == ("*",):
        return True
    if not v.only_ends:
        return False
    name, *values = v.only_ends
    return name in msg and (not values or msg[name] in values[0])


def unled(msg) -> bool:
    """Whether this command takes no lease (the row's `unled`). Whoever takes the lease has the machine, and the idle park's own move stops for them
    (host/served/idlepark.py `_working`), so a command that has no use for the machine must not take it."""
    v = find(msg)
    return v is not None and any(name in msg for name in v.unled)


Handler = Callable[[Any, Any, dict], None]  # (live, page, msg): one admitted command; ValueError: refused


def handler_for(table: dict[str, Handler], msg) -> Handler | None:
    """The registered handler of a command: its row's name ("calrun.current"), else its type's ("cal" for "cal.status"). None: none."""
    v = find(msg)
    if v is not None and v.name in table:
        return table[v.name]
    kind = msg.get("type") if isinstance(msg, dict) else None
    return table.get(kind) if isinstance(kind, str) else None


def admits(scope: str, v: Verb | None) -> bool:
    """Whether a hold of this scope admits the row (the one place that decides it: the row's own `scope`); a verb with no row is not its business."""
    return v is None or SCOPES.index(scope) <= SCOPES.index(v.scope)


def allowed(v: Verb | None, kind: str) -> str | None:
    """None, or why the verb is not on this machine: "not_on_kind: …" naming where it is."""
    if v is None:
        return None
    if kind not in v.kinds:
        return f"not_on_kind: {v.name} is not on the {kind} machine (it is on {', '.join(sorted(v.kinds))})"
    return None


def check(v: Verb | None, msg: dict) -> None:
    """The bounds the row's args declare, on the values the message gives (a number, or a list of them): ValueError when one lies outside.
    A message with no such argument is not checked here (the handler says what it needs)."""
    if v is None:
        return
    for a in v.args:
        if a.lo is None or a.name not in msg:
            continue
        given = msg[a.name]
        for x in given if isinstance(given, (list, tuple)) else [given]:
            if not is_number(x) or not a.lo <= x <= a.hi:
                raise ValueError(f"{v.name}: {a.name} {a.lo:g}..{a.hi:g}, not {x!r}")


def refusal(msg, message: str, to=None, kind: str = REAL, code: str | None = None) -> dict:
    """A refused command's answer to its page, the one shape on every machine (hwc's, with the verb row's `widget` and, when the host
    gave one, a stable `code` — "no_device", "not_on_kind": the message's prefix, the message then without it, else the `code` passed). The
    message loses the command's own prefix ("stopScript: …", "take.gui: …"): the page routes by `widget` and `re` (+`action` where the kind's
    rows say so), not by the words."""
    v = find(msg)
    code = m.group(1) if (m := CODE.match(message)) else code
    text = message[m.end() :] if m else message
    own = (msg.get("type"), msg.get("action")) if isinstance(msg, dict) else (None, None)
    for prefix in (f"{own[0]}.{own[1]}: ", f"{own[0]}: "):
        if own[0] is not None and text.startswith(prefix):
            text = text[len(prefix) :]
            break
    out = _hwc_refusal(msg, text, to, policy_for(kind))
    # the routing keys the page ends its ask by, on every verb that has them: the command's action (hwc names it only for the types of
    # its policy, so claim.take and the power verbs had none), and a reboot's leg (echoed, so each leg's ask ends on its own: no guessing)
    # echoed only as the schema states them (page.schema.json refusal): a malformed value is left out, never echoed back (the page ends
    # nothing on it); `ask` is the sequence the page stamped on the command (cmd.run), so a late refusal ends only the ask it answers
    if isinstance(own[1], str):
        out = {**out, "action": own[1]}
    leg = msg.get("leg") if isinstance(msg, dict) else None
    if own == ("power", "reboot") and is_int(leg) and 0 <= leg <= 5:
        out = {**out, "leg": leg}
    ask = msg.get("ask") if isinstance(msg, dict) else None
    if is_int(ask) and ask >= 1:
        out = {**out, "ask": ask}
    return {**out, **({"code": code} if code else {}), **({"widget": v.widget} if v is not None and v.widget else {})}


@functools.cache
def policy_for(kind: str) -> Policy:
    """hwc's Policy for this kind, derived from the rows that exist on it."""
    vs = on(kind)
    return Policy(
        urgent=frozenset(v.key for v in vs if v.urgent),
        coalesced=frozenset(v.type for v in vs if v.coalesced),
        drives=frozenset(v.type for v in vs if v.drives),
        free=frozenset(v.key for v in vs if v.lease == "free"),
        pausing=frozenset(v.key for v in vs if v.pausing),
        with_action=with_action() & {v.type for v in vs},
        refusal_action=frozenset(v.type for v in vs if v.route_by_action),
    )


def on(kind: str) -> tuple[Verb, ...]:
    return tuple(v for v in rows() if kind in v.kinds)


def stop_now_keys() -> frozenset[tuple[str, str | None]]:
    """The Stops that run at once on their own thread (host/served/reallive.py command): Stop, and a script's Stop."""
    return frozenset(v.key for v in rows() if v.stop_now)


def observe_keys() -> frozenset[tuple[str, str | None]]:
    """The rows that only read (Verb.observe)."""
    return frozenset(v.key for v in rows() if v.observe)


def taken(kind: str) -> set:
    """What a paused simulation takes (applied at once by the parked thread)."""
    return {v.key for v in on(kind) if v.paused_ok}


def message_types() -> set[str]:
    """Every command type of any kind: the session's admit knows them all, and refuses one that is not on its kind by `allowed`."""
    return {v.type for v in rows()}


def _data_flag(v: Verb) -> dict:
    """`data: true` on a data row (the page's gate reads it), nothing on the others."""
    return {"data": True} if v.data else {}


def hello_verbs(kind: str) -> list[dict]:
    """hello.verbs: the rows on this kind, as the pages and host.client read them. `bounds` and `defaults` (additive) are the
    numeric args' declared range and pre-fill, by name: the page builds and checks its messages from these, not from its own copy.
    `choices` (additive) is an enum argument's values, by name (its one list, host/*.py), so a page offers exactly what the host takes."""
    return [
        {
            "type": v.type,
            "action": v.action,
            "lease": v.lease,
            "urgent": v.urgent,
            "widget": v.widget,
            "cli": v.cli,
            "drives": v.drives,
            "pausedOk": v.paused_ok,
            "stopNow": v.stop_now,
            "stop": v.stop,
            **_data_flag(v),
            "power": v.power,  # the page's gate (web/control/gate/gate.js): the host's state refusals
            "args": {a.name + ("?" if a.optional else ""): a.type for a in v.args},
            "summary": v.summary,
            **(
                {"bounds": {a.name: [a.lo, a.hi] for a in v.args if a.lo is not None}}
                if any(a.lo is not None for a in v.args)
                else {}
            ),
            **(
                {"defaults": {a.name: a.default for a in v.args if a.default is not None}}
                if any(a.default is not None for a in v.args)
                else {}
            ),
            **(
                {"choices": {a.name: list(a.choices()) for a in v.args if a.source is not None}}
                if any(a.source for a in v.args)
                else {}
            ),
            **({"valueDefaults": _value_defaults(v)} if v.value_defaults else {}),
            **({"open": True} if v.open_args else {}),
            **({"guiOnly": list(v.gui_only)} if v.gui_only else {}),
        }
        for v in on(kind)
    ]


def with_value_defaults(v: Verb | None, msg: dict) -> dict:
    """msg with the row's value defaults filled where it leaves the arg out (the page does the same: web/control/verbmsg.js). One source
    for both: the CLI's `mode balance` gets the trial seconds the page's Balance press gets."""
    out = dict(msg)
    for enum, value, arg, dflt, unless in v.value_defaults if v else ():
        if out.get(enum) == value and arg not in out and unless not in out:
            out[arg] = dflt
    return out


def _value_defaults(v: Verb) -> dict:
    """hello.verbs valueDefaults: {enum arg: {its value: {arg: default}}} (a row's value_defaults, grouped; the page sends no `unless`)."""
    out: dict = {}
    for enum, value, arg, dflt, _unless in v.value_defaults:
        out.setdefault(enum, {}).setdefault(value, {})[arg] = dflt
    return out
