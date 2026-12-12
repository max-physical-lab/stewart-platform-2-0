"""host.client's command line: generated from the verb table (host/contract/verbtable.py) and the route table (host/tools/routetable.py).

    uv run python -m host.client [--hub dev|sim|real|emu:<port>|URL] [--timeout S] [--who S] <command> …
    uv run python -m host.client verbs        # what this hub takes (hello.verbs: type, action, lease, args, summary)

Every subcommand is a row's `cli` string: its leading words are the command, its arguments the row's schema. This is the
only module that builds an argparse (tests/test_verbs_parity.py). Built in, sending nothing: hello, frame, watch, wait, verbs.
The hub defaults to `dev` (127.0.0.1, deploy/ops.json), never to real: a hub that says it is real takes a lease command only when the command
line says `--hub real` literally. Each command first prints `[KIND device rig=R sha=S]` to stderr. A `lease` verb claims first
(and renews while it runs); Stop and a script's Stop never claim."""

from __future__ import annotations

import argparse
import json
import math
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
from host.base.rigdata import MOVE_SPEED
from host.tools.routetable import ROUTES, Route
from . import envelope
from .argtypes import TYPES, bounded, json_file, blob_file, params
from .api import SETTLE, Client, Refused
from host.base import tracking
from .digest import digest
from .envelope import Fail


def words(cli: str) -> list[str]:
    """A row's command words: its leading lowercase tokens (placeholders are upper case, flags start with -, [ is optional)."""
    out = []
    for tok in cli.split():
        if tok[0] in "[-" or not tok.islower() or any(c in tok for c in ",=|"):
            break
        out.append(tok)
    return out


ARG_HELP = {  # what a value is (its unit), by the verb row's type
    "pose|deg6|num": "pose x,y,z,roll,pitch,yaw (mm, deg; the platform) or `home`; the crank-level rig's theta: one number or six (deg)",
    "legs": "`all`, or leg numbers comma-separated (the first is 0)",
    "num": "a number",
}


def _arg_help(a: verbs.Arg) -> str | None:
    """The line `--help` gives an argument: what it is, its range and its default (the verb row's own)."""
    parts = [
        ARG_HELP.get(a.type, ""),
        f"{a.lo:g}..{a.hi:g}" if a.lo is not None and a.hi is not None else "",
        f"default {a.default:g}" if a.default is not None else "",
    ]
    return "; ".join(p for p in parts if p) or None


def _add(sp: argparse.ArgumentParser, a: verbs.Arg) -> None:
    if a.type == "params":
        sp.add_argument("params", nargs="*", metavar="k=v", default=[])
    elif a.type == "bool":
        sp.add_argument(f"--{a.name.replace('_', '-')}", dest=a.name, action=argparse.BooleanOptionalAction, default=None)
    elif a.type == "blob":  # a file's bytes, base64 in the message (the hub's max_msg bounds it: host/server.py)
        sp.add_argument(a.name, metavar="FILE", type=blob_file)
    elif a.type == "json":  # one JSON value, read from a file: `--<name> FILE`
        sp.add_argument(f"--{a.name}", dest=a.name, metavar="FILE", required=not a.optional, type=json_file)
    elif a.type == "traj":
        sp.add_argument("--traj", dest=a.name, metavar="FILE", required=not a.optional, type=json_file)
    else:
        kw: dict[str, Any] = {"choices": a.choices()} if a.type == "enum" else {"type": bounded(TYPES[a.type], a), "help": _arg_help(a)}
        if a.default is not None:  # a verb's pre-fill (verbs.Arg.default): the CLI sends it when none is given
            kw["default"] = a.default
        if a.pos:
            sp.add_argument(a.name, nargs="?" if a.optional or a.default is not None else None, **kw)
        else:
            sp.add_argument(f"--{a.name.replace('_', '-')}", dest=a.name, required=not a.optional and a.default is None, **kw)


def commands() -> list[tuple[list[str], verbs.Verb | Route]]:
    """Every generated command: (its words, its row). A row without `cli`, or a person's alone (gui_only "*"), has none."""
    out: list[tuple[list[str], verbs.Verb | Route]] = [(words(v.cli), v) for v in verbs.rows() if v.cli and "*" not in v.gui_only]
    return out + [(words(r.cli), r) for r in ROUTES if r.cli]


class AgentParser(argparse.ArgumentParser):
    """argparse whose usage error ends as the one document of the module (host/client/envelope.py: code `usage`), after its usage on stderr."""

    def error(self, message: str):
        self.print_usage(sys.stderr)
        envelope.emit(envelope.failure(self.prog.removeprefix("host.client").strip() or "usage", "usage", message, None))
        raise SystemExit(envelope.USAGE)  # (emit exits on a failure; this is for the type checker)


SCORED = ("move", "stream", "script")  # the verbs whose result carries the motion's score (host/base/tracking.py)


def _about(row) -> dict:
    """A command's help: the verb row's summary (in the listing and at the top of its own --help), and the score's fields for the verbs that return one."""
    if not isinstance(row, verbs.Verb):
        return {}
    return {"help": row.summary, "description": row.summary, **({"epilog": tracking.HELP} if row.type in SCORED else {})}


def parser() -> argparse.ArgumentParser:
    ap = AgentParser(prog="host.client", description=(__doc__ or "").splitlines()[0])
    ap.add_argument("--hub", default="dev", help="dev (default) | sim | real | emu:<port> | URL")
    ap.add_argument("--timeout", type=float, default=30.0, help="s to connect, and for a command to take effect")
    ap.add_argument("--who", help="what a claim calls this client (shown to the pages)")
    sub = ap.add_subparsers(dest="cmd", required=True)
    sub.add_parser("hello")
    sub.add_parser("frame")
    sub.add_parser("watch").add_argument("secs", nargs="?", type=float, default=10.0)
    sub.add_parser("wait").add_argument("state")
    sub.add_parser("status", help="the machine as an agent needs it: power and its way back, mode, pose, who drives, what is under way")
    sub.add_parser("verbs")
    groups: dict[str, Any] = {}
    for ws, row in commands():
        head, *rest = ws
        if rest:
            if head not in groups:
                groups[head] = sub.add_parser(head).add_subparsers(dest="sub", required=True)
            sp = groups[head].add_parser(rest[0], **_about(row))
        else:
            sp = sub.add_parser(head, **_about(row))
        sp.set_defaults(row=row)
        for a in row.args:
            _add(sp, a)
        if isinstance(row, verbs.Verb) and row.type == "move":
            sp.add_argument("--no-wait", action="store_true", help="return with the plan, not when the plate has arrived")
        if isinstance(row, verbs.Verb) and row.type == "mode":  # (the client's own: it drives `target` while the trial runs)
            sp.add_argument("--disturb", type=float, metavar="S", help="timed balance trial: every S s push the ball off with `target`, then bring it back")
    return ap


COMPILE_WAIT_S = 250.0  # s a `routines compile` may go without a word from the host (its walk's progress stirs the wait, Client.wait_until); the host answers one whose worker is silent COMPILE_S = CERTIFY_S = 120 s (host/served/realroutines.py), and that answer is the reason a compile fails
ESP_FLASH_S = 120.0  # s an `esp flash` may take (espflash.flash: ~15 s to send, BOOT to answer; a resend costs STALL)


def message(ns: argparse.Namespace) -> dict:
    """A verb's command line -> its message (the type, the action, the arguments given; k=v pairs at the top level)."""
    v: verbs.Verb = ns.row
    msg: dict = {"type": v.type, **({"action": v.action} if v.action else {})}
    for a in v.args:
        if a.type == "params":
            msg.update(params(ns.params))
        elif (
            vars(ns).get(a.name) is not None
        ):  # argparse's dests are the args' names (computed), an unset one is None; vars: a namespace is a dict of its dests
            msg[a.name] = vars(ns)[a.name]
    return verbs.with_value_defaults(v, msg)  # the page fills the same defaults (one source: the verb row)


def hub_url(hub: str) -> str:
    if hub in ("dev", "sim", "real"):
        return paths.url(hub)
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
    return f"[{kind.upper()} {dev} rig={rig_kind_of(hello)} sha={str(hello.get('build') or '-')[:12]}]"


def _route(url: str, r: Route, ns: argparse.Namespace, timeout: float) -> None:
    a = {x.name: vars(ns).get(x.name) for x in r.args}  # argparse's dests are computed names: unset ones are None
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
    except urllib.error.HTTPError as e:  # a route's refusal says why in its body ({error, message}: host/served/playframe.py)
        try:
            why = json.loads(e.read()).get("message")
        except (ValueError, AttributeError):
            why = None
        raise Fail("refused", why or str(e)) from e
    if (out := a.get("out")) is not None:
        with open(out, "wb") as f:
            f.write(data)
        print(json.dumps({"written": out, "bytes": len(data)}))
    else:
        print(data.decode())


def _recording_of(f: dict) -> dict | None:
    return f["host"].get("recording")  # {name, kind: script | session, t}: what the host says it is recording now


def run_script(c: Client, msg: dict, timeout: float) -> dict:
    """Start the script and print its state until it ends; a recorded one (a routine always is) is waited for until its file is written, and its name
    printed (`recorded.name`, the stamped one when `--record` gave none): the run is then read back exactly (`runs get NAME`)."""
    rec = msg.get("record")
    routine = msg.get("routine") is not None
    session = None  # the name of a session recording that holds an unnamed run (no bundle of its own)
    c.command(msg, lambda: c.frame()["host"]["script"] is not None, max(timeout, 30.0))
    while True:
        f = c.frame()
        if rec is None and routine and (r := _recording_of(f)) is not None:
            rec, session = (r["name"], None) if r["kind"] == "script" else (None, r["name"])
        if f["host"]["script"] is None:
            break
        print(json.dumps(f["host"]["script"]), flush=True)
        if c.wait_for(lambda f: f["host"]["script"] is None, 1.0):
            break
    return _run_ended(c, msg, rec, session, timeout)


def _run_ended(c: Client, msg: dict, rec: str | None, session: str | None, timeout: float) -> dict:
    """A script's end as the command's result: its score and recording; one that did not play out (a Stop, a fault, a lost lease) is a failure that keeps them."""
    recorded = c.wait_recorded(rec, max(timeout, 60.0)) if rec else None
    out = {
        "done": msg.get("name") or msg.get("routine"),
        **(
            {"score": recorded["tracking"]} if recorded and recorded.get("tracking") else {}
        ),  # (the recording's own: host/base/tracking.py, once, at its export)
        **({"recorded": recorded} if recorded else {}),
        **({"session_recording": session} if session else {}),
    }
    if recorded and recorded.get("ended") not in (None, "done"):
        raise Fail(
            "failed", f"the run ended {recorded['ended']}, not done: it stopped after {out.get('score', {}).get('secs', '?')} s of its script", result=out
        )
    return out


def _timed_trial(msg: dict) -> bool:
    return msg["type"] == "mode" and msg.get("mode") == "balance" and "secs" in msg


DISTURB_OUT = 1.2  # s the target stays out before it comes back to the centre
DISTURB_MIN = 4.0  # s: the shortest period (the way out, then a way back long enough to measure)
DISTURB_RADII = (40.0, 60.0, 80.0)  # mm, in turn (the reach is 105: host/served/realtarget.py)
GOLDEN_DEG = 137.508  # successive directions spread round the circle, the same sequence every run


def disturbance(n: int) -> tuple[float, float]:
    """Where the n-th disturbance sends the ball (mm, plate)."""
    a, r = math.radians(n * GOLDEN_DEG), DISTURB_RADII[n % len(DISTURB_RADII)]
    return round(r * math.cos(a), 1), round(r * math.sin(a), 1)


def disturb_loop(c: Client, every: float, over: Callable[[], bool]) -> None:
    """Until the trial is over, every `every` s: `target` out to the next point, DISTURB_OUT s later back to the centre. The law itself
    takes the ball out and recovers it: nothing moves the plate but the running Balance."""
    n = 0
    while not c.wait_until(over, every - DISTURB_OUT):
        try:
            x, y = disturbance(n)
            c.command({"type": "target", "x": x, "y": y})  # (returns after SETTLE s without a refusal)
            c.wait_until(over, DISTURB_OUT - SETTLE)
            c.command({"type": "target", "x": 0.0, "y": 0.0})
        except Refused:
            if not over():  # (the trial ended between the wait and the send: nothing to push any more)
                raise
        n += 1


def run_trial(c: Client, msg: dict, timeout: float, disturb: float | None = None) -> dict:
    """A timed trial (`mode balance --secs`): holds the lease until it ends, prints its verdict and checks (and the recording, when asked).
    `disturb`: push the ball off and let the trial recover it, every `disturb` s (`disturb_loop`)."""
    mark, rec = len(c.trials), msg.get("record")
    wait = float(msg["secs"]) + max(timeout, 180.0)  # (the way home is certified first)

    def over() -> bool:
        return len(c.trials) > mark

    if disturb is None:
        c.command(msg, over, wait)
    else:
        c.command(msg, lambda: over() or c.frame()["host"]["mode"] == "balance", wait)
        disturb_loop(c, disturb, over)
        if not c.wait_until(over, wait):
            raise TimeoutError(f"the trial did not end within {wait:g} s")
    trial = c.trials[mark]
    out = {"trial": trial, **({"recorded": c.wait_recorded(rec, max(timeout, 60.0))} if rec else {})}
    if not trial["ok"]:
        bad = "; ".join(f"{k['name']} {k['value']} (needs {k['limit']})" for k in trial["checks"] if not k["ok"])
        raise Fail("failed", f"the trial did not pass: {bad or 'no check says why'}", result=out)
    return out


def _ask(c: Client, msg: dict, timeout: float) -> object:
    from tools.estimate import timed  # the verb's estimate before it runs, and its run recorded (tools/estimate.py)

    label = " ".join(str(msg[k]) for k in ("type", "action") if msg.get(k))
    wait = timeout
    if msg.get("action") == "flash":
        wait = max(timeout, ESP_FLASH_S)
    elif (msg["type"], msg.get("action")) == ("routines", "compile"):
        wait = max(timeout, COMPILE_WAIT_S)
    return timed(f"client {label}", lambda: c.ask(msg, wait))


CLAIM_NOTE = "held while this command runs: every command claims by itself, so a claim alone leaves no holder"
ANSWERED = ("cal", "calrun", "fw", "esp", "fan", "routines", "runs")  # (they answer: the reply's data is the command's output; fw log: the console text)


class Ctx:
    """What one verb run needs: the client, the message, the command line's own timeout, disturb period and wait."""

    def __init__(self, c: Client, msg: dict, timeout: float, disturb: float | None = None, wait: bool = True):
        self.c, self.msg, self.timeout, self.disturb, self.wait = c, msg, timeout, disturb, wait


def _claim(x: Ctx) -> object:
    x.c.claim(x.timeout)
    return {"driver": x.c.you, "note": CLAIM_NOTE}


def _power(x: Ctx) -> object:
    x.c.power(x.msg["action"], x.timeout, **{k: v for k, v in x.msg.items() if k not in ("type", "action")})


def _arrived(out: dict, what: str) -> dict:
    """A motion's end as the command's result: `short` is a failure that still shows what happened (where it stopped and why)."""
    if out["outcome"] != "done":
        raise Fail("failed", f"{what} stopped short of its target: {out.get('why') or 'no reason in the frames'}", result=out)
    return out


def _move(x: Ctx) -> object:
    if rig_kind_of(x.c.hello()) == "crank-level":  # (no plan comes back: the engine's note does)
        return {"note": x.c.move_legs(x.msg)}
    dry = x.msg.get("dry") is True  # (no --speed: the server's own default, MOVE_SPEED)
    t_cmd = x.c.frame()["t"]  # (host time of the command: the score's start)
    plan = x.c.move(x.msg["target"], x.msg.get("speed", MOVE_SPEED["platform"]), dry, x.timeout)
    if dry or not x.wait:
        return plan
    return _arrived({**plan, **x.c.finish_move(plan, x.msg["target"], x.timeout, t_cmd)}, "the move")


def _stream(x: Ctx) -> object:
    t_cmd = x.c.frame()["t"]
    x.c.command(x.msg)
    if rig_kind_of(x.c.hello()) != "platform":  # (the crank-level rig answers in its note, as its move does)
        return {"note": str(x.c.frame(fresh=True).get("legs", {}).get("note", ""))}
    return _arrived(x.c.follow_stream(x.msg["target"], x.timeout, t_cmd), "the stream")


def _park(x: Ctx) -> object:
    dry = x.msg.get("dry") is True
    plan = x.c.park(x.msg.get("speed"), dry, x.timeout)
    return plan if dry else {**plan, "outcome": "done"}  # (park returns once the drives are off)


def _readiness(x: Ctx) -> object:
    doc = x.c.readiness(x.timeout)
    return doc["modes"][x.msg["mode"]] if x.msg.get("mode") else doc


def _mode(x: Ctx) -> object:
    if _timed_trial(x.msg):
        return run_trial(x.c, x.msg, x.timeout, x.disturb)
    x.c.command(x.msg)


def _stop_script(x: Ctx) -> object:
    x.c.stop_script()


HANDLERS: dict[str, Callable[[Ctx], object]] = {
    "claim": _claim,
    "power": _power,
    "move": _move,
    "stream": _stream,
    "park": _park,
    "readiness": _readiness,
    "mode": _mode,
    "stopScript": _stop_script,
    "script": lambda x: run_script(x.c, x.msg, x.timeout),
    **{k: (lambda x: _ask(x.c, x.msg, x.timeout)) for k in ANSWERED},
}


def _verb(c: Client, msg: dict, timeout: float, disturb: float | None = None, wait: bool = True) -> object:
    """Run one verb; what it returns is `result` of the command's document (None: its effect is in the state). A verb with no handler is sent as it is."""
    if msg.get("target") == "home":  # (`move --target home`: the pose hello.home names)
        msg = {**msg, "target": c.hello()["home"]}
    x = Ctx(c, msg, timeout, disturb, wait)
    if (handler := HANDLERS.get(msg["type"])) is not None:
        return handler(x)
    c.command(msg)
    return None


def _builtin(c: Client, ns: argparse.Namespace) -> object:
    """hello, frame and verbs print the hub's own document (a wire dump, nothing to wrap); status, watch and wait end as every command does."""
    if ns.cmd == "hello":
        print(json.dumps(c.hello()))
    elif ns.cmd == "frame":
        print(json.dumps(c.frame()))
    elif ns.cmd == "verbs":
        kind = kind_of(c.hello())[0]
        print(json.dumps(c.hello().get("verbs") or verbs.hello_verbs(kind, rig_kind_of(c.hello())), indent=1))
    elif ns.cmd == "watch":
        end = time.monotonic() + ns.secs
        while time.monotonic() < end:
            print(json.dumps(digest(c.frame(fresh=True))), flush=True)  # (one digest a second: the same keys `status` and every command's state say)
            time.sleep(1.0)
    elif ns.cmd == "wait" and not c.wait(ns.state, ns.timeout):
        raise Fail("timeout", f"not {ns.state} within {ns.timeout:g} s")
    return None


# a list that starts with a minus (`--target -12,12,5,0,-8,10`): argparse takes it for an option (only a lone negative number passes)
_NEG_LIST = re.compile(r"^-[\d.]+(,[-+\d.eE]*)+$")


def rig_kind_of(hello: dict) -> str:
    """The hub's rig: hello.machineInfo.rig (host/session/hostframe.py), else a bare hello's own, else the platform."""
    return (hello.get("machineInfo") or {}).get("rig") or hello.get("rig") or "platform"


def joined(argv: list[str]) -> list[str]:
    """`--opt -1,2` -> `--opt=-1,2`: a value that starts with a minus reaches its option."""
    out: list[str] = []
    for a in argv:
        if out and _NEG_LIST.match(a) and out[-1].startswith("--") and "=" not in out[-1]:
            out[-1] = f"{out[-1]}={a}"
        else:
            out.append(a)
    return out


def _disturb_period(ns: argparse.Namespace, msg: dict) -> float | None:
    """`--disturb S` (None: not given), refused unless it goes with a timed balance trial and leaves a way back to measure."""
    every = vars(ns).get("disturb")  # `--disturb` exists on some subcommands only
    if every is not None and not (_timed_trial(msg) and every >= DISTURB_MIN):
        raise Fail("refused", f"--disturb S goes with `mode balance --secs`, S >= {DISTURB_MIN:g}")
    return every


def _label(ns: argparse.Namespace, row) -> str:
    """The verb's name in the document: its command words (`power enable`, `mode`), or the built-in's."""
    if isinstance(row, (verbs.Verb, Route)) and row.cli:
        return " ".join(words(row.cli))
    return ns.cmd


def _state(c: Client | None) -> dict | None:
    """The digest of the machine as the command left it: a fresh frame, or the latest when none comes, or None with no connection."""
    if c is None:
        return None
    try:
        return digest(c.frame(fresh=True, timeout=2.0))
    except (TimeoutError, RuntimeError, ConnectionError, KeyError):
        try:
            return digest(c.frame(timeout=0.1))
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
    kind = kind_of(c.hello())[0]
    if why := verbs.allowed(row, kind, rig_kind_of(c.hello())):
        raise Fail("refused", why)
    if row.lease == "lease":
        if kind == "real" and ns.hub != "real":  # (the default is dev: only a literal `--hub real` says real)
            raise Fail("refused", "this hub is the real machine: say `--hub real` to command it")
        if msg["type"] != "claim":
            c.claim(min(ns.timeout, 5.0))
    result = _verb(c, msg, ns.timeout, _disturb_period(ns, msg), wait=not vars(ns).get("no_wait", False))
    envelope.emit(envelope.success(label, result, _state(c)))


def _ended(label: str, e: Exception, c: Client | None) -> dict:
    """The failed document of an exception that ended a command (host/client/envelope.py says which code)."""
    state = _state(c)
    if isinstance(e, Fail):
        return envelope.failure(label, e.code, e.message, state, result=e.result, **e.extra)
    if isinstance(e, Refused):
        home = c.hello().get("home") if c is not None and "Move home first" in str(e) else None  # (a routine starts at home: say where that is)
        return envelope.failure(label, "refused", str(e), state, re=e.re, cause=e.code, home=home)
    if isinstance(e, TimeoutError):
        return envelope.failure(label, "timeout", str(e), state)
    return envelope.failure(label, "connection", f"{type(e).__name__}: {e}", state)


def main(argv=None) -> None:
    argv = joined(sys.argv[1:] if argv is None else list(argv))
    ap = parser()
    ns = ap.parse_args(argv)
    row = vars(ns).get("row")  # watch and wait are subcommands without a verb row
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
        with Client(url, ns.timeout, who=ns.who) as c:
            _run(c, ns, row, msg, label)
    except (Fail, Refused, TimeoutError, ConnectionError, RuntimeError, OSError, aiohttp.ClientError) as e:
        envelope.emit(_ended(label, e, c))
