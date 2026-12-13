"""An answered verb's ask (host/client/cli.py): the wait it is given, and what of its answer an agent is shown."""

from __future__ import annotations

import argparse
import json
from typing import Any

from host.tools.routetable import ROUTES

from .api import Client
from .digest import ball_speed
from .reasons import stale_reads

COMPILE_WAIT_S = 250.0  # s a `routines compile` may go without a word from the host (its walk's progress stirs the wait, Client.wait_until); the host answers one whose worker is silent COMPILE_S = CERTIFY_S = 120 s (host/served/realroutines.py), and that answer is the reason a compile fails
ESP_FLASH_S = 120.0  # s an `esp flash` may take (espflash.flash: ~15 s to send, BOOT to answer; a resend costs STALL)


QUICK = frozenset(
    {("runs", "list"), ("runs", "delete"), ("routines", "list"), ("routines", "get"), ("routines", "save"), ("routines", "delete")}
)  # answered at once: no estimate line (its "N runs on oscar" is the run history's, not the catalogue's)

WAIT_STATES = ("on", "off", "stopped", "fault", "ball_at_rest")  # what `wait` takes: the power states, and the ball's rest (Client.wait)


def route_usage() -> list[str]:
    """The usage lines of the commands that are HTTP routes, not hub verbs (`runs get NAME`, `runs frames ...`: host/tools/routetable.py)."""
    return [r.cli for r in ROUTES if r.cli]


def wait_late(c: Client, state: str, timeout: float) -> str:
    """Why `wait STATE` timed out, in what the last frame says (the machine's own clock runs slower than wall time under load, so it is only one of the causes)."""
    f = c.frame()
    speed = ball_speed(f) if state == "ball_at_rest" else None
    what = f"the ball was still moving ({speed:.1f} mm/s)" if speed is not None else f"not {state}"
    return f"{what} after {timeout:g} s of wall clock (state.t runs at the machine's own pace, slower than wall time under load; it stands still while the world is paused)"


BUILTIN_USAGE = (
    "status",
    "watch [SECS]",
    "wait on|off|stopped|fault|ball_at_rest",
    "frame",
    "hello",
    "verbs [--full]",
)  # (the commands that are not hub verbs: cli.py parser)


STATUS_HELP = "the machine as an agent needs it: t (the machine's own clock, s; slower than wall time under load), power and its way back, mode, pose [x y z mm, roll pitch yaw deg], driver (the lease holder's session number, null = nobody), lease (only while another page holds it: who it is, what it runs and the way past it), drives (only when they differ: one per leg 0-5), what is under way"

NO_END = "unknown: the recording holds no end (cut off, or older than the field)"


def tripped(got: dict) -> dict:
    """`runs list` with each run's `trip`: null when it ran to its end, else `ended`'s words (a guard trip or a fault ends a run); no end line: `NO_END`."""
    return {**got, "runs": [{**r, "trip": None if r.get("ended") == "done" else r.get("ended") or NO_END} for r in got.get("runs", [])]}


def ask(c: Client, msg: dict, timeout: float) -> object:
    from tools.estimate import timed  # the verb's estimate before it runs, and its run recorded (tools/estimate.py)

    label = " ".join(str(msg[k]) for k in ("type", "action") if msg.get(k))
    wait = timeout
    if msg.get("action") == "flash":
        wait = max(timeout, ESP_FLASH_S)
    elif (msg["type"], msg.get("action")) == ("routines", "compile"):
        wait = max(timeout, COMPILE_WAIT_S)
    got = c.ask(msg, wait) if (msg["type"], msg.get("action")) in QUICK else timed(f"client {label}", lambda: c.ask(msg, wait))
    if label == "runs list" and isinstance(got, dict):
        got = tripped(got)
    if (
        label == "routines compile" and isinstance(got, dict) and isinstance(got.get("plot"), dict)
    ):  # (the page's plot data is 9/10 of the answer: not an agent's)
        got = {**got, "plot": {"omitted": "the control page's plot data", "samples": len(got["plot"].get("t") or [])}}
    if label == "routines list" and isinstance(got, dict) and not got.get("routines"):
        got = {
            **got,
            "note": "no routine is saved here: `routines compile GEN --params '{}'` (GEN: see its --help) answers an id, `routines save NAME --compiled ID` keeps it, `run --routine NAME` plays it",
        }
    return got


def _parameter(p: dict) -> str:
    """One line of a generator's parameter (host/routines/schema.py describe): key, what it takes, its default."""
    default = json.dumps(p["default"], separators=(",", ":"))
    if p["kind"] == "table":
        takes = f"rows of {{{', '.join(_parameter(c) for c in p['columns'])}}} (JSON only)"
    elif p["kind"] == "enum":
        takes = "|".join(p["choices"])
    else:
        takes = f"{p['lo']:g}..{p['hi']:g}" + (f" {p['unit']}" if p["unit"] else "") + (" (one, or six)" if p["kind"] == "vec6" else "")
    return f"{p['key']}={default} [{takes}]"


def generators_help() -> str:
    """Every generator and its parameters with their limits and defaults, from the one catalogue (host/routines/generators)."""
    from host.routines.generators import catalogue  # lazy: scipy, ~2 s, only when this help is asked

    lines = ["generators (GEN), each parameter as key=default [what it takes]:"]
    for g in catalogue():
        lines += [f"  {g['name']}: {g['doc']}", *(f"    {_parameter(p)}" for p in g["params"])]
    return "\n".join(lines)


def help_with_generators(sp: argparse.ArgumentParser) -> None:
    """`routines compile --help` ends with `generators_help`."""
    usage = sp.format_help
    sp.format_help = lambda: f"{usage()}\n{generators_help()}\n"


RUN_NOTE = (
    "the recording's sample arrays are left out (`--out FILE` writes the whole document). meta.ended = `done`: it ran to its end; anything else is why it stopped "
    "(a guard trip or fault says so there, and in meta.events, the session's event log lines it kept; both empty/done = nothing tripped; no meta.ended at all: how it ended is unknown, the recording was cut off or is older than the field). meta.tracking = its score (host/base/tracking.py; read.legs_ms[i] is leg i's own read age (legs are numbered 0-5 everywhere), null = never read; read.oldest_legs = the leg numbers with the largest max, so the oldest read ([] = no leg was read); read.age_ms counts only the samples where all six had been read, at_s = when its max was); "
    "meta.loop = the 800 Hz loop: overruns = ticks that started over a period late, late_by = what held the tick before, lock (a command or plan held it), work (its own computing) or wake (the OS did not run it in time); skipped = ticks never run"
)


def run_brief(path: str, doc: Any) -> Any:
    """`runs get NAME` without `--out`: the recording's own facts and its score; its sample arrays (megabytes) as counts."""
    if not (path.startswith("/runs/") and path.endswith(".json") and isinstance(doc, dict)):
        return doc

    def counted(v: Any) -> Any:  # (a long list at any depth: the IMU's stream sits in meta.streams)
        if isinstance(v, list):
            return {"n": len(v)} if len(v) > 20 else v
        return {k: counted(x) for k, x in v.items()} if isinstance(v, dict) else v

    brief = counted({k: v for k, v in doc.items() if k != "extra"})
    brief["extra"] = counted(doc.get("extra") or {})
    mark = stale_reads((doc.get("meta") or {}).get("tracking") or {})
    return {**brief, **({"warning": mark} if mark else {}), "note": RUN_NOTE}


def readiness_power(out: Any, power: str, nxt: list) -> Any:
    """`readiness`'s answer with the drives' state beside it: it lists move, stream and script as ok at any power (they are offered whatever it is),
    and the machine must be on to run them."""
    if power == "on" or not isinstance(out, dict):
        return out
    how = f" (`{nxt[0]}` first)" if nxt else ""
    return {**out, "power": f"{power}: move, stream and script are listed ok here whatever the power, but run only with the drives on{how}"}
