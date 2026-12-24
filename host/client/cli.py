"""host.client's command line: generated from the verb table (host/contract/verbtable.py) and the route table (host/tools/routetable.py).

    uv run python -m host.client [--hub dev|sim|real|emu:<port>|URL] [--timeout S] [--who S] <command> …
    uv run python -m host.client verbs        # what this hub takes: each command's usage line (`<command> --help` says what it does; --full: hello.verbs, the wire rows)

Every subcommand is a row's `cli` string: its leading words are the command, its arguments the row's schema. This is the
only module that builds an argparse (tests/test_verbs_parity.py). Built in, sending nothing: hello, frame, watch, wait, verbs.
The hub defaults to `dev` (127.0.0.1, deploy/ops.json), never to real: a hub that says it is real takes a lease command only when the command
line says `--hub real` literally. Each command first prints `[KIND device rig=R sha=S]` to stderr. A `lease` verb claims first
(and renews while it runs); Stop and a script's Stop never claim."""

from __future__ import annotations

import argparse
import contextlib
import json
import os
import re
import sys
import time
import urllib.error
import urllib.request
from collections.abc import Callable
from typing import Any

import aiohttp

from core import paths
from host.contract import verbs
from host.tools.routetable import ROUTES, Route
import host.client.envelope as envelope  # (the module itself: `from host.client import` would make the package and this module import each other)
from .argtypes import TYPES, JsonOrPairs, bounded, pose_target, blob_file, params
from .api import Client, Refused
from .asks import (
    WAIT_STATES,
    Unsaid,
    ask,
    hello_said,
    new_emulator,
    readiness_holder,
    readiness_power,
    route_brief,
    wait_answer,
)
from .digest import busy_why, digest, way_out
from .envelope import Fail
from .help import (
    BUILTIN_USAGE,
    NOTES,
    STATUS_HELP,
    about,
    command_words,
    grouped_usage,
    help_with_generators,
    unsplit,
    usage_hint,
)
from .trials import DISTURB_MIN, claim_for, run_script, run_trial, script_clock, timed_trial


ARG_HELP = {  # what a value is (its unit), by the verb row's type
    "pose": "pose x,y,z,roll,pitch,yaw (mm, deg)",
    "legs": "`all`, or leg numbers comma-separated (the first is 0)",
    "num": "a number",
    "xy": "x,y (mm, plate frame, from the plate centre): the point balance rests the ball at, within the reach",
}


def _arg_help(a: verbs.Arg) -> str | None:
    """The line `--help` gives an argument: what it is, its range and its default (the verb row's own)."""
    parts = [
        ARG_HELP.get(a.type, ""),
        f"{a.lo:g}..{a.hi:g}" if a.lo is not None and a.hi is not None else "",
        f"default {a.default:g}" if a.default is not None else "",
    ]
    return "; ".join(p for p in parts if p) or None


def _add(sp: argparse.ArgumentParser, a: verbs.Arg, usage: str) -> None:
    if a.type == "params":
        sp.add_argument("params", nargs="*", metavar="k=v", default=[])
    elif a.type == "bool":
        sp.add_argument(
            f"--{a.name.replace('_', '-')}", dest=a.name, action=argparse.BooleanOptionalAction, default=None
        )
    elif a.type == "blob":  # a file's bytes, base64 in the message (the hub's max_msg bounds it: host/server.py)
        sp.add_argument(a.name, metavar="FILE", type=blob_file)
    elif a.type == "json":  # one JSON value, in place or read from a file, or k=v pairs: `--<name> JSON|FILE|k=v …`
        sp.add_argument(
            f"--{a.name}", dest=a.name, metavar="JSON|FILE|k=v", nargs="+", required=not a.optional, action=JsonOrPairs
        )
    elif a.type == "pose" and a.name == "target":
        sp.add_argument("--target", type=pose_target, required=True, help=ARG_HELP["pose"] + " or home")
    else:
        kw: dict[str, Any] = (
            {"choices": a.choices()} if a.type == "enum" else {"type": bounded(TYPES[a.type], a), "help": _arg_help(a)}
        )
        if a.default is not None:  # a verb's pre-fill (verbs.Arg.default): the CLI sends it when none is given
            kw["default"] = a.default
        flag = f"--{a.name.replace('_', '-')}"
        if a.pos:
            sp.add_argument(a.name, nargs="?" if a.optional or a.default is not None else None, **kw)
        elif (
            a.optional and f"[{flag} [" in usage
        ):  # the usage leaves the option's value out (`[--list [N]]`): alone, it sends nothing
            sp.add_argument(flag, dest=a.name, nargs="?", **kw)
        else:
            sp.add_argument(flag, dest=a.name, required=not a.optional and a.default is None, **kw)


def commands() -> list[tuple[list[str], verbs.Verb | Route]]:
    """Every generated command: (its words, its row). A row without `cli`, or a person's alone (gui_only "*"), has none."""
    out: list[tuple[list[str], verbs.Verb | Route]] = [
        (command_words(v.cli), v) for v in verbs.rows() if v.cli and "*" not in v.gui_only
    ]
    return out + [(command_words(r.cli), r) for r in ROUTES if r.cli]


class AgentParser(argparse.ArgumentParser):
    """argparse whose usage error ends as the one document of the module (host/client/envelope.py: code `usage`), after its usage on stderr."""

    def error(self, message: str):
        self.print_usage(sys.stderr)
        envelope.emit(
            envelope.failure(
                self.prog.removeprefix("host.client").strip() or "usage", "usage", message + usage_hint(message), None
            )
        )
        raise SystemExit(envelope.USAGE)  # (emit exits on a failure; this is for the type checker)


def parser(full: bool = False) -> argparse.ArgumentParser:
    """`full`: the command line says --full, so --help prints the long explanations too (host/client/help.py)."""
    ap = AgentParser(prog="host.client", description=(__doc__ or "").splitlines()[0], epilog=NOTES)
    ap.add_argument("--hub", default="dev", help="dev (default) | sim | real | emu:<port> | URL")
    ap.add_argument(
        "--timeout", type=float, default=Unsaid(30.0), help="s to connect, and for a command to take effect"
    )
    ap.add_argument(
        "--who",
        help="what a claim calls this client (shown to the pages, kept in recordings; default: SP2_WHO, else the Claude session id)",
    )
    sub = ap.add_subparsers(dest="cmd", required=True)
    sub.add_parser("hello", help="machine, rig, home, modes, build").add_argument(
        "--full", action="store_true", help="every key but verbs"
    )
    _full(sub.add_parser("frame"))
    watch = sub.add_parser("watch")
    watch.add_argument("secs", nargs="?", type=float, default=10.0)
    _full(watch)
    wait = sub.add_parser(
        "wait",
        help="until the power state is STATE (ball_at_rest: the ball rests; idle: nothing moves), within --timeout",
    )
    wait.add_argument(
        "state",
        choices=WAIT_STATES,
        help="on/off/stopped/fault: the drives' power state; idle: no motion (a script has ended); ball_at_rest",
    )
    wait.add_argument(
        "--timeout",
        type=float,
        default=argparse.SUPPRESS,
        help="s to wait (default 30; `idle` waits out a running script)",
    )
    _full(wait)
    _full(sub.add_parser("status", description=STATUS_HELP))
    sub.add_parser(
        "verbs",
        help="what this hub takes: each command's usage line (`<command> --help`: its summary; --full: the wire rows)",
    ).add_argument(
        "--full",
        action="store_true",
        help="the hub's whole rows (type, action, lease, args, ...) as the pages read them",
    )
    groups: dict[str, Any] = {}
    for ws, row in commands():
        head, *rest = ws
        if rest:
            if head not in groups:
                groups[head] = sub.add_parser(head).add_subparsers(dest="sub", required=True)
            sp = groups[head].add_parser(rest[0], **about(row, full))
        else:
            sp = sub.add_parser(head, **about(row, full))
        sp.set_defaults(row=row)
        for a in row.args:
            _add(sp, a, row.cli or "")
        if isinstance(row, verbs.Verb) and (row.type, row.action) == ("routines", "compile"):
            help_with_generators(sp)
        for o in (
            row.client_opts if isinstance(row, verbs.Verb) else ()
        ):  # (the client's own, never in the message: the row names them, #725)
            kw: dict[str, Any] = (
                {"action": "store_true"}
                if o.kind == "flag"
                else {"type": str if o.kind == "str" else float, "metavar": o.metavar}
            )
            sp.add_argument(f"--{o.name}", dest=o.name.replace("-", "_"), help=o.help, **kw)
        _full(sp)
    return ap


def _full(sp: argparse.ArgumentParser) -> None:
    """`--full` on every command (the module's epilog says it once; a command that has its own says it in its usage)."""
    with contextlib.suppress(argparse.ArgumentError):
        sp.add_argument("--full", action="store_true", help=argparse.SUPPRESS)


def message(ns: argparse.Namespace) -> dict:
    """A verb's command line -> its message (the type, the action, the arguments given; k=v pairs at the top level)."""
    v: verbs.Verb = ns.row
    msg: dict = {"type": v.type, **({"action": v.action} if v.action else {})}
    for a in v.args:
        if a.type == "params":
            extra = params(ns.params)
            taken = {
                "type",
                "action",
                *(x.name for x in v.args),
            }  # (a pair names a parameter, never a field the verb row has: #641)
            if clash := sorted(taken & extra.keys()):
                raise ValueError(f"k=v {', '.join(clash)}: that is the verb's own field, not a parameter")
            msg.update(extra)
        elif (
            vars(ns).get(a.name) is not None
        ):  # argparse's dests are the args' names (computed), an unset one is None; vars: a namespace is a dict of its dests
            msg[a.name] = vars(ns)[a.name]
    return verbs.with_value_defaults(v, msg)  # the page fills the same defaults (one source: the verb row)


def hub_url(hub: str) -> str:
    if hub in ("dev", "sim", "real"):
        try:
            return paths.url(hub)
        except (
            OSError
        ) as e:  # (SP2_ENDPOINTS names a file that is not there or not readable: a usage error, not a traceback)
            raise ValueError(f"--hub {hub}: the endpoint table cannot be read: {e.strerror or e}") from e
    if hub.startswith("emu:"):
        return f"http://127.0.0.1:{int(hub[4:])}"
    if hub.startswith(("http://", "https://")):
        return hub
    raise ValueError(f"--hub {hub!r}: dev | sim | real | emu:<port> | URL")


def kind_of(hello: dict) -> tuple[str, str]:
    """(kind, device) from a hello: `machine` is "emu" or "real:<dev>" (hostframe.identity sets it on every hub)."""
    kind, _, dev = str(hello["machine"]).partition(":")
    return kind, dev or "-"


def banner(hello: dict) -> str:
    kind, dev = kind_of(hello)
    return f"[{kind.upper()} {dev} rig={verbs.rig_of_hello(hello)} sha={str(hello.get('build') or '-')[:12]}]"


def _out_usable(out: str) -> None:
    """`--out` is a file this process can write: its folder exists and takes it (a usage error naming the path, before the hub is asked: a local
    file is not a lost connection, #640)."""
    if os.path.isdir(out):
        raise Fail("usage", f"--out {out}: a folder, not a file")
    folder = os.path.dirname(os.path.abspath(out))
    if not os.path.isdir(folder):
        raise Fail("usage", f"--out {out}: the folder {folder} does not exist")
    if not os.access(out if os.path.exists(out) else folder, os.W_OK):
        raise Fail("usage", f"--out {out}: not writable")


def _route(url: str, r: Route, ns: argparse.Namespace, timeout: float) -> None:
    a = {x.name: vars(ns).get(x.name) for x in r.args}  # argparse's dests are computed names: unset ones are None
    if (dest := a.get("out")) is not None:
        _out_usable(str(dest))
    body = r.body(a)
    req = urllib.request.Request(
        url.rstrip("/") + r.url(a),
        method="GET" if body is None else "POST",
        data=None if body is None else json.dumps(body).encode(),
        headers={"Content-Type": "application/json"},
    )
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            data = resp.read()
    except (
        urllib.error.HTTPError
    ) as e:  # a route's refusal says why in its body ({error, message}: host/served/playframe.py)
        try:
            why = json.loads(e.read()).get("message")
        except (ValueError, AttributeError):
            why = None
        raise Fail("refused", why or str(e)) from e
    if (out := a.get("out")) is not None:
        try:
            with open(out, "wb") as f:
                f.write(data)
        except OSError as e:  # (a disk that took no more: the file is the local side's, not the hub's)
            raise Fail("failed", f"--out {out}: {e.strerror or e}") from e
        envelope.emit(envelope.success(_label(ns, r), {"written": out, "bytes": len(data)}, None))
    else:
        try:
            result: object = json.loads(data)
        except ValueError:  # (a route that answers text)
            result = {"text": data.decode(errors="replace")}
        envelope.emit(envelope.success(_label(ns, r), route_brief(r.path, result, bool(vars(ns).get("full"))), None))


CLAIM_NOTE = "held while this command runs: every command claims by itself, so a claim alone leaves no holder"
# answered: the reply's data is the command's output (fw log: its text)
RECALIBRATE_S = (
    900.0  # s: `cal recalibrate` waits this long for the job's end (four looks and moves home at the recovery's speed)
)
ANSWERED = ("cal", "calrun", "fw", "esp", "fan", "light", "ladder", "routines", "runs", "sense", "job")


class Ctx:
    """What one verb run needs: the client, the message, the command line's own timeout, disturb period and wait."""

    def __init__(
        self,
        c: Client,
        msg: dict,
        timeout: float,
        disturb: tuple[float, bool] | None = None,
        wait: bool = True,
        opts: dict | None = None,
    ):
        self.c = c
        self.msg = msg
        self.timeout = timeout
        self.disturb = disturb
        self.wait = wait
        self.opts = opts or {}


def _claim(x: Ctx) -> object:
    claim_for(x.c, "claim", x.timeout, "claim")
    return {"driver": x.c.you, "note": CLAIM_NOTE}


def _power(x: Ctx) -> object:
    if x.msg["action"] == "motor":  # (answered: the G474's own supply state is the command's result)
        return x.c.ask(x.msg, x.timeout)
    x.c.power(x.msg["action"], x.timeout, **{k: v for k, v in x.msg.items() if k not in ("type", "action")})


def _arrived(out: dict, what: str) -> dict:
    """A motion's end as the command's result: anything but `done` is a failure that still shows what happened (where it stopped and why)."""
    if out["outcome"] != "done":
        how = (
            "stopped short of its target"
            if out["outcome"] == "short"
            else "ended on stale reads: where it stands is not known"
        )
        raise Fail("failed", f"{what} {how}: {out.get('why') or 'no reason in the frames'}", result=out)
    return out


def _move(x: Ctx) -> object:
    dry = x.msg.get("dry") is True  # (no --speed: the server's own default, host/served/realmove.py)
    t_cmd = x.c.frame()["t"]  # (host time of the command: the score's start)
    plan = x.c.move(x.msg["target"], x.msg.get("speed"), dry, x.timeout)
    if dry or not x.wait:
        return plan
    return _arrived({**plan, **x.c.finish_move(plan, x.msg["target"], x.timeout, t_cmd)}, "the move")


def _stream(x: Ctx) -> object:
    t_cmd = x.c.frame()["t"]
    x.c.command(x.msg)
    return _arrived(x.c.follow_stream(x.msg["target"], x.timeout, t_cmd), "the stream")


def _park(x: Ctx) -> object:
    if "after" in x.msg:  # only the wait is said: nothing moves, and the hub answers with its idle park's state
        return {"park": x.c.ask(x.msg, x.timeout)}
    dry = x.msg.get("dry") is True
    plan = x.c.park(x.msg.get("speed"), dry, x.timeout)
    return plan if dry else {**plan, "outcome": "done"}  # (park returns once the drives are off)


def _recalibrated(c: Client) -> float | None:
    """When the calibration that the latest frame shows as ended did end (host s), None: one runs, or none has ended."""
    job = c.frame()["host"].get("recalibrate") or {}
    return None if job.get("running") or not job.get("result") else job["result"]["at"]


def _calrun(x: Ctx) -> object:
    if x.msg.get("action") != "recalibrate" or not x.wait:
        return ask(x.c, x.msg, x.timeout, x.opts)
    before = _recalibrated(x.c)
    ask(x.c, x.msg, x.timeout, x.opts)
    # Why: the reply can come before the first frame that shows the job, and the frame at hand then still carries the last job's result.
    if not x.c.wait_until(lambda: _recalibrated(x.c) not in (None, before), RECALIBRATE_S, "the recovery"):
        raise TimeoutError(f"cal recalibrate did not end within {RECALIBRATE_S:g} s: `status` says where it stands")
    out = x.c.frame()["host"]["recalibrate"]["result"]
    if not out["ok"]:
        raise Fail("failed", f"cal recalibrate: {out['code']}: {out['why']}", result=out)
    return out


def _readiness(x: Ctx) -> object:
    doc = x.c.readiness(x.timeout)
    f = x.c.frame()
    p = f["host"]["power"]
    out = readiness_holder(
        doc["modes"][mode] if (mode := x.msg.get("mode")) else doc,
        mode,
        way_out(f, x.c.you, x.c.who),
        busy_why(f["host"]),
    )
    return readiness_power(out, mode, p["state"], list(p.get("next", [])))


def _mode(x: Ctx) -> object:
    if timed_trial(x.msg):
        every, stay = x.disturb or (None, False)
        return run_trial(x.c, x.msg, x.timeout, every, stay)
    x.c.command(x.msg)


def _stop_script(x: Ctx) -> object:
    x.c.stop_script()


def _sim(x: Ctx) -> object:
    if x.msg.get("action") == "preview":  # (its answer is the predicted flight: a document, not the state)
        return x.c.preview(x.msg, x.timeout)
    x.c.command(x.msg)
    return new_emulator(x.c, x.timeout) if x.msg.get("action") in ("kind", "reset") else None


def routine_named(x: Ctx) -> dict:
    """Translate `run NAME` to the saved routine's wire message."""
    name = x.msg.get("name")
    if name in (None, "routine") or x.msg.get("routine") is not None:
        return x.msg
    return {**x.msg, "name": "routine", "routine": name}


def _script(x: Ctx) -> object:
    if "action" in x.msg:  # pause, resume: of the run under way, which goes on or stands after the command
        return script_clock(x.c, x.msg, x.timeout)
    return run_script(x.c, routine_named(x), x.timeout)


HANDLERS: dict[str, Callable[[Ctx], object]] = {
    "sim": _sim,
    "claim": _claim,
    "power": _power,
    "move": _move,
    "stream": _stream,
    "park": _park,
    "readiness": _readiness,
    "mode": _mode,
    "stopScript": _stop_script,
    "script": _script,
    **{k: (lambda x: ask(x.c, x.msg, x.timeout, x.opts)) for k in ANSWERED},
    "calrun": _calrun,
}


def _verb(
    c: Client,
    msg: dict,
    timeout: float,
    disturb: tuple[float, bool] | None = None,
    wait: bool = True,
    opts: dict | None = None,
) -> object:
    """Run one verb; what it returns is `result` of the command's document (None: its effect is in the state). A verb with no handler is sent as it is."""
    if msg.get("target") == "home":  # (`move --target home`: the pose hello.home names)
        msg = {**msg, "target": c.hello()["home"]}
    x = Ctx(c, msg, timeout, disturb, wait, opts)
    if (handler := HANDLERS.get(msg["type"])) is not None:
        return handler(x)
    c.command(msg)
    return None


def _builtin(c: Client, ns: argparse.Namespace) -> object:
    """hello, frame and verbs print the hub's own document (a wire dump, nothing to wrap); status, watch and wait end as every command does."""
    if ns.cmd == "hello":
        print(json.dumps(hello_said(c.hello(), ns.full)))
    elif ns.cmd == "frame":
        print(json.dumps(c.frame()))
    elif ns.cmd == "verbs":
        rows = c.hello().get("verbs") or verbs.hello_verbs(kind_of(c.hello())[0])
        print(
            json.dumps(rows if ns.full else {"state": _state(c), **grouped_usage(rows)}, indent=1)
        )  # (the state: no `status` needed first)
    elif ns.cmd == "watch":
        end = time.monotonic() + ns.secs
        while time.monotonic() < end:
            print(
                json.dumps(digest(c.frame(fresh=True), _hello(c), mine=c.who)), flush=True
            )  # (one digest a second: the same keys `status` and every command's state say)
            time.sleep(1.0)
    elif ns.cmd == "wait":
        return wait_answer(c, ns)
    return None


# a list that starts with a minus (`--target -12,12,5,0,-8,10`): argparse takes it for an option (only a lone negative number passes)
_NEG_LIST = re.compile(r"^-[\d.]+(?:[eE][-+]?\d+)?(?:,[-+\d.eE]*)+$")  # (-12,5 and -1e3,2: numbers, not an option)


def joined(argv: list[str]) -> list[str]:
    """`--opt -1,2` -> `--opt=-1,2`: a value that starts with a minus reaches its option."""
    out: list[str] = []
    for a in argv:
        if out and _NEG_LIST.match(a) and out[-1].startswith("--") and "=" not in out[-1]:
            out[-1] = f"{out[-1]}={a}"
        else:
            out.append(a)
    return out


def _disturb_period(ns: argparse.Namespace, msg: dict) -> tuple[float, bool] | None:
    """`--disturb S` or `--steps S` as (S, stay) (None: neither), refused unless it goes with a timed balance trial and leaves time to measure."""
    out, back = vars(ns).get("disturb"), vars(ns).get("steps")  # (they exist on some subcommands only)
    every = back if out is None else out
    if every is not None and not (timed_trial(msg) and every >= DISTURB_MIN and (out is None or back is None)):
        raise Fail(
            "refused", f"--disturb S or --steps S (one of them) goes with `mode balance --secs`, S >= {DISTURB_MIN:g}"
        )
    return None if every is None else (every, out is None)


def _label(ns: argparse.Namespace, row) -> str:
    """The verb's name in the document: its command words (`power enable`, `mode`), or the built-in's."""
    if isinstance(row, (verbs.Verb, Route)) and row.cli:
        return " ".join(command_words(row.cli))
    return ns.cmd


def _hello(c: Client) -> dict | None:
    """The hub's hello (the client caches it): what every pose in a digest is read against; None before one."""
    try:
        return c.hello()
    except ConnectionError:
        return None


def _state(c: Client | None) -> dict | None:
    """The digest of the machine as the command left it: a fresh frame, or the latest when none comes, or None with no connection."""
    if c is None:
        return None
    try:
        return digest(c.frame(fresh=True, timeout=2.0), _hello(c), c.you, c.who)
    except (
        KeyboardInterrupt
    ):  # (a second Ctrl-C while the failed document is being made: the document without the state, not a traceback)
        return None
    except (TimeoutError, RuntimeError, ConnectionError, KeyError):
        try:
            return digest(c.frame(timeout=0.1), _hello(c), c.you, c.who)
        except (TimeoutError, RuntimeError, ConnectionError, KeyError):
            return None


def _run(c: Client, ns: argparse.Namespace, row, msg: dict | None, label: str) -> None:
    """One command on a connected client: the claim a lease verb needs, the verb, and its document."""
    print(banner(c.hello()), file=sys.stderr, flush=True)
    if msg is None or not isinstance(row, verbs.Verb):
        result = _builtin(c, ns)
        if ns.cmd not in ("hello", "frame", "verbs"):
            envelope.emit(envelope.success(label, result, _state(c)))
        return
    disturb = _disturb_period(
        ns, msg
    )  # (a refusal that needs no hub comes before anything is taken from it: before the claim)
    kind = kind_of(c.hello())[0]
    if why := verbs.allowed(row, kind):
        raise Fail("refused", why)
    if row.lease == "lease":
        if kind == "real" and ns.hub != "real":  # (the default is dev: only a literal `--hub real` says real)
            raise Fail("refused", "this hub is the real machine: say `--hub real` to command it")
        if msg["type"] != "claim" and not (verbs.unled(msg) and not (c.frame().get("lease") or {}).get("ttl")):
            claim_for(
                c,
                msg["type"],
                min(ns.timeout, 5.0),
                " ".join(filter(None, (label, msg.get("routine") or msg.get("mode")))),
            )
    result = _verb(c, msg, ns.timeout, disturb, wait=not vars(ns).get("no_wait", False), opts=vars(ns))
    envelope.emit(envelope.success(label, result, _state(c)))


def failure_doc(label: str, e: BaseException, c: Client | None) -> dict:
    """The failed document of an exception that ended a command (host/client/envelope.py says which code)."""
    state = _state(c)
    if isinstance(e, Fail):
        return envelope.failure(label, e.code, e.message, state, result=e.result, **e.extra)
    if isinstance(e, Refused):
        return envelope.failure(label, "refused", str(e), state, re=e.re, cause=e.code, job=e.job)
    if isinstance(e, TimeoutError):
        return envelope.failure(label, "timeout", str(e), state)
    if isinstance(e, KeyboardInterrupt):
        return envelope.failure(
            label,
            "interrupted",
            "interrupted (Ctrl-C) before it ended: the lease is let go and the hub holds the machine where it is (see state)",
            state,
        )
    if isinstance(e, (ConnectionError, RuntimeError, OSError, aiohttp.ClientError)):
        return envelope.failure(label, "connection", f"{type(e).__name__}: {e}", state)
    return envelope.failure(
        label, "internal", f"{type(e).__name__}: {e}", state
    )  # (not foreseen: still the one document, naming what it was)


def main(argv=None) -> None:
    heads = {ws[0] for ws, _ in commands()} | {u.split()[0] for u in BUILTIN_USAGE}
    argv = joined(unsplit(sys.argv[1:] if argv is None else list(argv), heads))
    envelope.begin()
    ap = parser("--full" in argv)
    ns = ap.parse_args(argv)
    row = vars(ns).get("row")  # watch and wait are subcommands without a verb row
    envelope.keep_full(bool(vars(ns).get("full")))
    try:
        url = hub_url(ns.hub)
    except ValueError as e:
        ap.error(str(e))
    label = _label(ns, row)
    try:
        msg = message(ns) if isinstance(row, verbs.Verb) else None
    except (argparse.ArgumentTypeError, ValueError) as e:
        ap.error(str(e))
    c: Client | None = None
    try:
        if isinstance(row, Route):
            return _route(url, row, ns, ns.timeout)
        with Client(
            url,
            ns.timeout,
            who=ns.who or os.environ.get("SP2_WHO") or os.environ.get("CLAUDE_CODE_SESSION_ID", "")[:8] or None,
        ) as c:
            _run(c, ns, row, msg, label)
    except (KeyboardInterrupt, Exception) as e:  # noqa: BLE001 whatever ends a command ends it with the one document (#640); SystemExit passes
        if envelope.emitted():  # (the command's document is out: a Ctrl-C or an error while the connection closes is not a second one, #670)
            return
        envelope.emit(failure_doc(label, e, c))
