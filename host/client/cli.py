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
import base64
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
from .api import SETTLE, Client, Refused


def words(cli: str) -> list[str]:
    """A row's command words: its leading lowercase tokens (placeholders are upper case, flags start with -, [ is optional)."""
    out = []
    for tok in cli.split():
        if tok[0] in "[-" or not tok.islower() or any(c in tok for c in ",=|"):
            break
        out.append(tok)
    return out


def _floats(n: int | None):
    def parse(text: str) -> list:
        v = [float(x) for x in text.split(",")]
        if n is not None and len(v) != n:
            raise argparse.ArgumentTypeError(f"{text!r}: {n} comma-separated numbers")
        return v

    return parse


def _legs(text: str):
    return "all" if text == "all" else [int(x) for x in text.split(",")]


def _ma6(text: str) -> list:
    v = [int(x) for x in text.split(",")]
    if len(v) not in (1, 6):
        raise argparse.ArgumentTypeError(f"{text!r}: 6 comma-separated integers, or one (every leg's)")
    return v * 6 if len(v) == 1 else v  # one value: the six legs' (a type rule, not a CLI special case)


def _target(text: str) -> float | list[float]:
    """A rig-typed target ("pose|deg6|num"): one number (the theta of every leg in --legs), or six comma-separated numbers (a pose on the
    platform, six thetas on the crank-level rig: the rig says which)."""
    parts = text.split(",")
    if len(parts) == 1:
        return float(text)
    if len(parts) != 6:
        raise argparse.ArgumentTypeError(f"{text!r}: one number, or six comma-separated numbers")
    return [float(p) for p in parts]


TYPES: dict[str, Any] = {
    "num": float,
    "int": int,
    "leg": int,
    "str": str,
    "slug": str,
    "pose": _floats(6),
    "deg6": _floats(6),
    "ma6": _ma6,
    "legs": _legs,
    "pose|deg6|num": _target,
}


def params(pairs: list[str]) -> dict:
    """k=v … -> {k: num|str}; a pair without `=` is a usage error."""
    out = {}
    for p in pairs:
        k, eq, v = p.partition("=")
        if not eq or not k:
            raise argparse.ArgumentTypeError(f"{p!r}: key=value")
        try:
            out[k] = float(v)
        except ValueError:
            out[k] = v
    return out


def _json_file(path: str):
    with open(path) as f:
        return json.load(f)


def _add(sp: argparse.ArgumentParser, a: verbs.Arg) -> None:
    if a.type == "params":
        sp.add_argument("params", nargs="*", metavar="k=v", default=[])
    elif a.type == "bool":
        sp.add_argument(f"--{a.name.replace('_', '-')}", dest=a.name, action=argparse.BooleanOptionalAction, default=None)
    elif a.type == "blob":  # a file's bytes, base64 in the message (the hub's max_msg bounds it: host/server.py)
        sp.add_argument(a.name, metavar="FILE", type=lambda f: base64.b64encode(open(f, "rb").read()).decode())
    elif a.type == "json":  # one JSON value, read from a file: `--<name> FILE`
        sp.add_argument(f"--{a.name}", dest=a.name, metavar="FILE", required=not a.optional, type=_json_file)
    elif a.type == "traj":
        sp.add_argument("--traj", dest=a.name, metavar="FILE", required=not a.optional, type=lambda f: json.loads(open(f).read()))
    else:
        kw: dict[str, Any] = {"choices": a.choices()} if a.type == "enum" else {"type": _bounded(TYPES[a.type], a)}
        if a.default is not None:  # a verb's pre-fill (verbs.Arg.default): the CLI sends it when none is given
            kw["default"] = a.default
        if a.pos:
            sp.add_argument(a.name, nargs="?" if a.optional or a.default is not None else None, **kw)
        else:
            sp.add_argument(f"--{a.name.replace('_', '-')}", dest=a.name, required=not a.optional and a.default is None, **kw)


def _bounded(conv, a: verbs.Arg):
    """The converter of a bounded argument: the host's bounds (verbs.Arg lo, hi) checked at the command line, a list (six values) too."""
    if a.lo is None:
        return conv

    def checked(x: str):
        v = conv(x)
        for y in v if isinstance(v, list) else [v]:
            if not a.lo <= y <= a.hi:
                raise argparse.ArgumentTypeError(f"{a.name} {a.lo:g}..{a.hi:g}, not {y:g}")
        return v

    return checked


def commands() -> list[tuple[list[str], verbs.Verb | Route]]:
    """Every generated command: (its words, its row). A row without `cli`, or a person's alone (gui_only "*"), has none."""
    out: list[tuple[list[str], verbs.Verb | Route]] = [(words(v.cli), v) for v in verbs.rows() if v.cli and "*" not in v.gui_only]
    return out + [(words(r.cli), r) for r in ROUTES if r.cli]


def parser() -> argparse.ArgumentParser:
    ap = argparse.ArgumentParser(prog="host.client", description=(__doc__ or "").splitlines()[0])
    ap.add_argument("--hub", default="dev", help="dev (default) | sim | real | emu:<port> | URL")
    ap.add_argument("--timeout", type=float, default=30.0, help="s to connect, and for a command to take effect")
    ap.add_argument("--who", help="what a claim calls this client (shown to the pages)")
    sub = ap.add_subparsers(dest="cmd", required=True)
    sub.add_parser("hello")
    sub.add_parser("frame")
    sub.add_parser("watch").add_argument("secs", nargs="?", type=float, default=10.0)
    sub.add_parser("wait").add_argument("state")
    sub.add_parser("verbs")
    groups: dict[str, Any] = {}
    for ws, row in commands():
        head, *rest = ws
        if rest:
            if head not in groups:
                groups[head] = sub.add_parser(head).add_subparsers(dest="sub", required=True)
            sp = groups[head].add_parser(rest[0], help=row.summary if isinstance(row, verbs.Verb) else None)
        else:
            sp = sub.add_parser(head, help=row.summary if isinstance(row, verbs.Verb) else None)
        sp.set_defaults(row=row)
        for a in row.args:
            _add(sp, a)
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
    raise SystemExit(f"--hub {hub!r}: dev | sim | real | emu:<port> | URL")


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
        raise SystemExit(f"Refused: {why or e}") from e
    if (out := a.get("out")) is not None:
        with open(out, "wb") as f:
            f.write(data)
        print(json.dumps({"written": out, "bytes": len(data)}))
    else:
        print(data.decode())


def _recording_of(f: dict) -> dict | None:
    return f["host"].get("recording")  # {name, kind: script | session, t}: what the host says it is recording now


def run_script(c: Client, msg: dict, timeout: float) -> None:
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
    print(
        json.dumps(
            {
                "done": msg.get("name") or msg.get("routine"),
                **({"recorded": c.wait_recorded(rec, max(timeout, 60.0))} if rec else {}),
                **({"session_recording": session} if session else {}),
            }
        )
    )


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


def run_trial(c: Client, msg: dict, timeout: float, disturb: float | None = None) -> None:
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
    print(json.dumps({"trial": trial, **({"recorded": c.wait_recorded(rec, max(timeout, 60.0))} if rec else {})}))
    if not trial["ok"]:
        sys.exit(1)


def _ask(c: Client, msg: dict, timeout: float) -> None:
    from tools.estimate import timed  # the verb's estimate before it runs, and its run recorded (tools/estimate.py)

    label = " ".join(str(msg[k]) for k in ("type", "action") if msg.get(k))
    wait = timeout
    if msg.get("action") == "flash":
        wait = max(timeout, ESP_FLASH_S)
    elif (msg["type"], msg.get("action")) == ("routines", "compile"):
        wait = max(timeout, COMPILE_WAIT_S)
    print(json.dumps(timed(f"client {label}", lambda: c.ask(msg, wait))))


def _verb(c: Client, msg: dict, timeout: float, disturb: float | None = None) -> None:
    kind = msg["type"]
    if kind == "claim":
        c.claim(timeout)
        print(json.dumps({"driver": c.you}))
    elif kind == "power":
        c.power(msg["action"], timeout, **{k: v for k, v in msg.items() if k not in ("type", "action")})
    elif kind == "move" and rig_kind_of(c.hello()) == "crank-level":  # (no plan comes back: the engine's note does)
        print(json.dumps({"note": c.move_legs(msg)}))
    elif kind == "move":  # (no --speed: the server's own default, MOVE_SPEED)
        print(json.dumps(c.move(msg["target"], msg.get("speed", MOVE_SPEED["platform"]), msg.get("dry") is True, timeout)))
    elif kind == "park":
        print(json.dumps(c.park(msg.get("speed"), msg.get("dry") is True, timeout)))
    elif kind == "script":
        run_script(c, msg, timeout)
    elif _timed_trial(msg):
        run_trial(c, msg, timeout, disturb)
    elif kind == "stopScript":
        c.stop_script()
    elif kind == "readiness":
        doc = c.readiness(timeout)
        print(json.dumps(doc["modes"][msg["mode"]] if msg.get("mode") else doc))
    elif kind in ("cal", "calrun", "fw", "esp", "fan", "routines", "runs"):  # (they answer: the reply's data is the command's output; fw log: the console text)
        _ask(c, msg, timeout)
    else:
        c.command(msg)


def _builtin(c: Client, ns: argparse.Namespace) -> None:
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
            f = c.frame(fresh=True)
            print(json.dumps({"t": f["t"], "power": f["host"]["power"]["state"], "pose": f["host"]["pose"], "driver": f.get("driver")}))
            time.sleep(1.0)
    elif not c.wait(ns.state, ns.timeout):
        sys.exit(f"not {ns.state} within {ns.timeout:g} s")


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
        sys.exit(f"Refused: --disturb S goes with `mode balance --secs`, S >= {DISTURB_MIN:g}")
    return every


def main(argv=None) -> None:
    argv = joined(sys.argv[1:] if argv is None else list(argv))
    ap = parser()
    ns = ap.parse_args(argv)
    url, row = hub_url(ns.hub), vars(ns).get("row")  # watch and wait are subcommands without a verb row
    try:
        msg = message(ns) if isinstance(row, verbs.Verb) else None
    except (argparse.ArgumentTypeError, ValueError) as e:
        ap.error(str(e))
    try:
        if isinstance(row, Route):
            return _route(url, row, ns, ns.timeout)
        with Client(url, ns.timeout, who=ns.who) as c:
            print(banner(c.hello()), file=sys.stderr, flush=True)
            if msg is None or not isinstance(row, verbs.Verb):
                return _builtin(c, ns)
            kind = kind_of(c.hello())[0]
            if why := verbs.allowed(row, kind, rig_kind_of(c.hello())):
                sys.exit(f"Refused: {why}")
            if row.lease == "lease":
                if kind == "real" and ns.hub != "real":  # (the default is dev: only a literal `--hub real` says real)
                    sys.exit("Refused: this hub is the real machine: say `--hub real` to command it")
                if msg["type"] != "claim":
                    c.claim(min(ns.timeout, 5.0))
            _verb(c, msg, ns.timeout, _disturb_period(ns, msg))
    except (Refused, TimeoutError, ConnectionError, RuntimeError, OSError, aiohttp.ClientError) as e:
        sys.exit(f"{type(e).__name__}: {e}")
