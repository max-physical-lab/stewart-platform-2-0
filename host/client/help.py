"""What the client's --help and `verbs` say that no verb row does: the HTTP routes, the client's own commands, the generators' parameters."""

from __future__ import annotations

import argparse
import json
import textwrap
from typing import Any

from host.base import tracking
from host.contract import verbs
from host.tools.routetable import ROUTES

BUILTIN_USAGE = (
    "status",
    "watch [SECS]",
    "wait on|off|stopped|fault|ball_at_rest|idle [--timeout S]",
    "frame",
    "hello [--full]",
    "verbs [--full]",
)  # (the commands that are not hub verbs: cli.py parser)


STATUS_HELP = "the machine as an agent needs it: t (the machine's own clock, s; slower than wall time under load), power and its way back, mode, busy (a motion is under way; `mode` alone keeps naming the last one), pose [x y z mm, roll pitch yaw deg, in the base's (encoders') frame], home, level [roll, pitch] deg that makes the plate level to gravity (command these as roll, pitch for a level plate; only `balance` adds them itself; [0, 0] also where none is measured; level_why: why a stored one is not applied), driver (the lease holder's session number, null = nobody), lease (only while another page holds it: who it is, what it runs and the way past it), drives (only when they differ: one per leg 0-5), what is under way"


ZSH_NOTE = (
    'zsh does not split a variable into words: keep this client in a function, `h() { uv run python -m host.client --hub HUB "$@"; }`, not in `H="..."; $H`'
)
NOTES = f"A reply says what the next step needs: `--full` on any command prints all of it. {ZSH_NOTE}"


def grouped_usage(rows: list[dict]) -> dict:
    """`verbs`: every command's usage line (the hub's verb rows, the HTTP routes of host/tools/routetable.py, the client's own), by what it does to the
    machine."""
    reads = {(v.type, v.action) for v in verbs.rows() if v.observe}
    keys = ("moves, powers or calibrates the machine", "stops (no lease needed)", "reads", "simulated world", "recordings, routines, devices")
    out: dict[str, Any] = {k: [] for k in keys}
    for r in rows:
        if not r.get("cli"):
            continue
        key = 1 if r.get("stop") else 3 if r["type"] == "sim" else 0 if r.get("drives") else 2 if (r["type"], r.get("action")) in reads else 4
        out[keys[key]].append(r["cli"])
    out["reads"] += [*(r.cli for r in ROUTES if r.cli), *BUILTIN_USAGE]
    return {**out, "note": NOTES}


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
    from host.routines.generators import NOTES, catalogue  # lazy: scipy, ~2 s, only when this help is asked

    lines = ["generators (GEN), each parameter as key=default [what it takes]; poses and amplitudes are offsets from home:"]
    for g in catalogue():
        note = NOTES.get(g["name"])
        lines += [f"  {g['name']}: {g['doc']}", *([f"    {note}"] if note else []), *(f"    {_parameter(p)}" for p in g["params"])]
    return "\n".join(lines)


def help_with_generators(sp: argparse.ArgumentParser) -> None:
    """`routines compile --help` ends with `generators_help`."""
    usage = sp.format_help
    sp.format_help = lambda: f"{usage()}\n{generators_help()}\n"


SCORED = {  # the verbs whose result carries a score, and its fields (host/base/tracking.py): a motion's, or a Balance trial's ball
    **dict.fromkeys(("move", "stream", "script"), tracking.HELP),
    "mode": tracking.BALL_HELP
    + " `recorded.tracking` beside it is the plate's own score (the same name, track_mm, of the plate's distance from its setpoint), not the ball's.",
}


def about(row) -> dict:
    """A command's help: the verb row's summary (in the listing and at the top of its own --help), and the score's fields for the verbs that return one."""
    if not isinstance(row, verbs.Verb):
        return {}
    lines = row.summary.split("\n")  # (a summary with lines keeps them in its own --help; the listing takes the first)
    epilog = SCORED.get(row.type)
    about: dict[str, Any] = {"help": lines[0].replace("%", "%%"), "description": row.summary}  # (argparse %-formats a `help` string, not a `description`)
    if len(lines) > 1:
        about["description"] = "\n".join(textwrap.fill(x, 79, subsequent_indent="  " if x.startswith(("-", " ")) else "") for x in lines)
        about["formatter_class"] = argparse.RawDescriptionHelpFormatter
        epilog = epilog and textwrap.fill(epilog, 79)
    return {**about, **({"epilog": epilog} if epilog else {})}


def unsplit(argv: list[str], heads: set[str]) -> list[str]:
    """A command handed over as one word (`"mode --help"`, `"sim place"`) as the words it names: zsh does not split a variable, so a loop over
    commands sends each as the command's name. Only the command's own word, and only one that starts with a command."""
    i = 0
    while i < len(argv) and argv[i].startswith("--"):  # (the client's own options come first: --hub H, --hub=H)
        i += 1 if "=" in argv[i] else 2
    if i >= len(argv) or len(words := argv[i].split()) < 2 or words[0] not in heads:
        return argv
    return [*argv[:i], *words, *argv[i + 1 :]]


def usage_hint(message: str) -> str:
    """What a usage error leaves out: a `--flag` where the command takes `k=v`."""
    if "unrecognized arguments: --" in message:
        return ". `<command> --help` lists a command's arguments; where it says k=v they are written `xy=1,2`, not `--at 1,2`"
    return ""
