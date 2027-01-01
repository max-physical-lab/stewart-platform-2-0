"""host.client's command line: generated from the verb table (host/contract/verbtable.py) and the route table (host/tools/routetable.py).

The parser and a command's course are hwc.client.cli's.

    uv run python -m host.client [--hub dev|sim|real|emu:<port>|URL] [--timeout S] [--who S] <command> …
    uv run python -m host.client verbs        # what this hub takes: each command's usage line (`<command> --help` says what it does; --full: hello.verbs, the wire rows)

The hub defaults to `dev` (127.0.0.1, deploy/ops.json), never to real: a hub that says it is real takes a lease command only when the command
line says `--hub real` literally. Each command first prints `[KIND device rig=R sha=S]` to stderr."""

from __future__ import annotations

import argparse
from collections.abc import Callable
from typing import Any

from core import paths
from host.base.rigdata import rig_of_hello
from host.contract.verbtable import VERBS as verbs
from host.tools.routetable import ROUTES
from hwc.client import cli as shared
from hwc.client.cli import Ctx, joined, kind_of
from hwc.client.envelope import Fail
from hwc.serve.verbs import Arg

from .api import Client
from .argtypes import TYPES, pose_target
from .asks import (
    WAIT_STATES,
    ask,
    hello_said,
    new_emulator,
    readiness_holder,
    route_brief,
    wait_answer,
)
from .brief import BRIEF
from .digest import busy_why, digest, way_out
from .help import (
    BUILTIN_USAGE,
    NOTES,
    STATUS_HELP,
    about,
    grouped_usage,
    help_with_generators,
    usage_hint,
)
from .trials import run_script, run_trial, timed_trial

__all__ = [
    "Ctx",
    "HANDLERS",
    "commands",
    "failure_doc",
    "hub_url",
    "joined",
    "main",
    "message",
    "parser",
    "routine_named",
]


ARG_HELP = {  # what a value is (its unit), by the verb row's type
    "pose": "pose x,y,z,roll,pitch,yaw (mm, deg)",
    "num": "a number",
    "xy": "x,y (mm, plate frame, from the plate centre): the point balance rests the ball at, within the reach",
}


RECALIBRATE_S = (
    900.0  # s: `cal recalibrate` waits this long for the job's end (four looks and moves home at the recovery's speed)
)
ANSWERED = ("cal", "calrun", "fw", "esp", "fan", "light", "routines", "runs", "sense", "job")


DRIVES_BOOT_S = 15.0  # s `power motor on` waits for the drives (one boots in about 3 s)


def _drives_settled(frame: dict) -> bool:
    """The drives can be used (every leg reads), or a turn wait names what is left for a person. While a wait stands with nothing to name, its
    next look ends it: `next` is not yet the machine's."""
    if waiting := frame["host"]["power"].get("waiting"):
        return bool(waiting["next"])
    return frame["board"]["state"] not in ("booting", "no_motor_power", "legs_unread")


def _power(x: Ctx) -> object:
    if x.msg["action"] == "motor":  # (answered: the G474's own supply state is the command's result)
        got = x.c.ask(x.msg, x.timeout)
        if x.msg["state"] == "on":
            x.c.wait_for(_drives_settled, min(x.timeout, DRIVES_BOOT_S))
        return got
    x.c.power(x.msg["action"], x.timeout, **{k: v for k, v in x.msg.items() if k not in ("type", "action")})


def _arrived(out: dict, what: str) -> dict:
    """A motion's end as the command's result: anything but `done` is a failure that still shows what happened (where it stopped and why)."""
    if out["outcome"] != "done":
        short = out["outcome"] == "short"
        how = "stopped short of its target" if short else f"did not arrive (outcome {out['outcome']})"
        raise Fail("failed", f"{what} {how}: {out['why']}", result=out)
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
    return readiness_holder(
        doc["modes"][mode] if (mode := x.msg.get("mode")) else doc,
        mode,
        way_out(f, x.c.you, x.c.who),
        busy_why(f["host"]),
    )


def _mode(x: Ctx) -> object:
    if timed_trial(x.msg):
        return run_trial(x.c, x.msg, x.timeout)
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
    return run_script(x.c, routine_named(x), x.timeout)


HANDLERS: dict[str, Callable[[Ctx], object]] = {
    **shared.Cli.handlers,
    "sim": _sim,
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


class PlatformCli(shared.Cli):
    prog = "host.client"
    description = (__doc__ or "").splitlines()[0]
    epilog = NOTES
    verbs = verbs
    routes = ROUTES
    handlers = HANDLERS
    arg_types = TYPES
    arg_help = ARG_HELP
    who_env = "SP2_WHO"
    who_help = "what a claim calls this client (shown to the pages, kept in recordings; default: SP2_WHO, else the Claude session id)"
    builtin_usage = BUILTIN_USAGE
    status_help = STATUS_HELP
    wait_states = WAIT_STATES
    wait_help = "until the power state is STATE (ball_at_rest: the ball rests; idle: nothing moves), within --timeout"
    state_help = "on/off/stopped/fault: the drives' power state; idle: no motion (a script has ended); ball_at_rest"
    brief = BRIEF

    def named_url(self, name: str) -> str:
        try:
            return paths.url(name)
        except (
            OSError
        ) as e:  # (SP2_ENDPOINTS names a file that is not there or not readable: a usage error, not a traceback)
            raise ValueError(f"--hub {name}: the endpoint table cannot be read: {e.strerror or e}") from e

    def client(self, url: str, timeout: float, who: str | None) -> Client:
        return Client(url, timeout, who=who)

    def banner(self, hello: dict) -> str:
        kind, dev = kind_of(hello)
        return f"[{kind.upper()} {dev} rig={rig_of_hello(hello)} sha={str(hello.get('build') or '-')[:12]}]"

    def digest(self, frame: dict, hello: dict | None, me: int | None, mine: str | None) -> dict:
        return digest(frame, hello, me, mine)

    def hello_said(self, hello: dict, full: bool) -> dict:
        return hello_said(hello, full)

    def grouped_usage(self, rows: list[dict]) -> dict:
        return grouped_usage(rows)

    def about(self, row, full: bool) -> dict:
        return about(row, full)

    def add_arg(self, sp: argparse.ArgumentParser, a: Arg, usage: str) -> None:
        if a.type == "pose" and a.name == "target":
            sp.add_argument("--target", type=pose_target, required=True, help=ARG_HELP["pose"] + " or home")
        else:
            super().add_arg(sp, a, usage)

    def extra_help(self, sp: argparse.ArgumentParser, row) -> None:
        if (getattr(row, "type", None), getattr(row, "action", None)) == ("routines", "compile"):
            help_with_generators(sp)

    def usage_hint(self, message: str) -> str:
        return usage_hint(message)

    def wait_answer(self, c: Any, ns: argparse.Namespace) -> object:
        return wait_answer(c, ns)

    def route_shown(self, path: str, result: object, full: bool) -> object:
        return route_brief(path, result, full)

    def prepared(self, c: Any, msg: dict) -> dict:
        if msg.get("target") == "home":  # (`move --target home`: the pose hello.home names)
            return {**msg, "target": c.hello()["home"]}
        return msg

    def claim_doing(self, label: str, msg: dict) -> str:
        return " ".join(filter(None, (label, msg.get("routine") or msg.get("mode"))))

    def job_hint(self, job: str) -> str:
        return f"; `job {job}` says what became of the move"


CLI = PlatformCli()
commands = CLI.commands
parser = CLI.parser
message = CLI.message
hub_url = CLI.hub_url
failure_doc = CLI.failure_doc
main = CLI.main
