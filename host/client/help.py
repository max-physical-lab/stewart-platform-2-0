"""What the client's --help and `verbs` say that no verb row does: the HTTP routes, the client's own commands, the generators' parameters."""

from __future__ import annotations

import argparse
import itertools
import json
import re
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
NOTES = f"A reply says what the next step needs: `--full` on any command prints all of it (with `--help`: the long explanations). {ZSH_NOTE}"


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


def _default(p: dict) -> str:
    """A parameter's default as short as the compile takes it: a number without its `.0`, six equal values as one, a table's rows by the keys that differ
    from their column's default (a key left out takes it)."""
    d = p["default"]
    if p["kind"] == "table":
        base = {c["key"]: c["default"] for c in p["columns"]}
        d = [{k: v for k, v in row.items() if v != base[k]} for row in d]
    elif p["kind"] == "vec6" and len(set(d)) == 1:
        d = d[0]
    return re.sub(r"\.0(?=[,\]}]|$)", "", json.dumps(d, separators=(",", ":")))


def _takes(p: dict) -> str:
    """What follows a parameter's key: its default and what it takes."""
    if p["kind"] == "table":  # (columns beside each other that take and default the same are said once: x,y,z=0 [..])
        said = itertools.groupby(p["columns"], key=_takes)
        takes = f"rows of {{{', '.join(','.join(c['key'] for c in same) + rest for rest, same in said)}}} (JSON only)"
    elif p["kind"] == "enum":
        takes = "|".join(p["choices"])
    else:
        takes = f"{p['lo']:g}..{p['hi']:g}" + (f" {p['unit']}" if p["unit"] else "") + (" (one, or six)" if p["kind"] == "vec6" else "")
    return f"={_default(p)} [{takes}]"


def generators_help() -> str:
    """Every generator and its parameters with their limits and defaults, from the one catalogue (host/routines/generators)."""
    from host.routines.generators import NOTES, catalogue  # lazy: scipy, ~2 s, only when this help is asked

    lines = ["generators (GEN), each parameter as key=default [what it takes]; poses and amplitudes are offsets from home:"]
    for g in catalogue():
        note = NOTES.get(g["name"])
        lines += [f"  {g['name']}: {g['doc']}", *([f"    {note}"] if note else []), *(f"    {p['key']}{_takes(p)}" for p in g["params"])]
    return "\n".join(lines)


def help_with_generators(sp: argparse.ArgumentParser) -> None:
    """`routines compile --help` ends with `generators_help`."""
    usage = sp.format_help
    sp.format_help = lambda: f"{usage()}\n{generators_help()}\n"


# the verbs whose own result carries a score, by (type, action), and its fields (host/base/tracking.py): a motion's, or a Balance trial's ball
SCORED: dict[tuple[str, str | None], str] = {
    **dict.fromkeys((("move", None), ("stream", None), ("script", None)), tracking.HELP),
    ("mode", None): tracking.BALL_HELP
    + " `recorded.tracking` beside it is the plate's own score (the same name, track_mm, of the plate's distance from its setpoint), not the ball's.",
}
SCORE_POINTER = "What the fields of result.score mean: `--help --full`."


def listed(row, full: bool) -> dict:
    """A command's line in a listing (`--help`, `<head> --help`): its usage after its words; with --full, its summary's first line."""
    if full:
        text = row.summary.split("\n")[0] if isinstance(row, verbs.Verb) else ""
    else:
        text = " ".join((row.cli or "").split()[len(command_words(row.cli or "")) :])
    return {"help": text.replace("%", "%%")} if text else {}  # (argparse %-formats a `help` string, not a `description`)


def about(row, full: bool) -> dict:
    """A command's help: its line in the listing, the verb row's summary at the top of its own --help, and, for the verbs that return one, the score's
    fields (--full; else the line that says where they are)."""
    if not isinstance(row, verbs.Verb):
        return listed(row, full)
    lines = row.summary.split("\n")  # (a summary with lines keeps them in its own --help; the listing takes the first)
    score = SCORED.get((row.type, row.action))
    epilog = score if full or not score else SCORE_POINTER
    about: dict[str, Any] = {**listed(row, full), "description": row.summary}
    if len(lines) > 1:
        about["description"] = "\n".join(textwrap.fill(x, 79, subsequent_indent="  " if x.startswith(("-", " ")) else "") for x in lines)
        about["formatter_class"] = argparse.RawDescriptionHelpFormatter
        epilog = epilog and textwrap.fill(epilog, 79)
    return {**about, **({"epilog": epilog} if epilog else {})}


def command_words(cli: str) -> list[str]:
    """A row's command words: its leading lowercase tokens (placeholders are upper case, flags start with -, [ is optional)."""
    out = []
    for tok in cli.split():
        if tok[0] in "[-" or not tok.islower() or any(c in tok for c in ",=|"):
            break
        out.append(tok)
    return out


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
