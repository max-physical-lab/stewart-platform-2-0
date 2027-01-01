"""What the client's --help and `verbs` say that no verb row does: the HTTP routes, the client's own commands, the generators' parameters."""

from __future__ import annotations

import argparse
import itertools
import json
import re
import textwrap
from typing import Any

from hwc.serve.verbs import Verb
from host.base import ballscore, tracking
from host.contract.verbtable import VERBS as verbs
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


ZSH_NOTE = 'zsh does not split a variable into words: keep this client in a function, `h() { uv run python -m host.client --hub HUB "$@"; }`, not in `H="..."; $H`'
NOTES = f"`<command> --help`: its flags and meaning (`--full`: all of it). A command claims by itself; its reply says the state after. {ZSH_NOTE}"


# what `verbs` says in full, by (type, action): the commands a task is made of, each with what its `--help` was asked for (agentbench 12-14: an agent
# read `--help` and the state before acting). tests/test_client_hub.py holds every word and flag to the verb row.
EVERYDAY: dict[tuple[str, str | None], str] = {
    (
        "mode",
        None,
    ): "mode balance --secs S [--at X,Y] [--record ID]  (a timed trial, the ball on the plate first: `sense` says; mode idle stops it)",
    (
        "move",
        None,
    ): "move --target x,y,z,roll,pitch,yaw|home [--speed S] [--dry]  (moves unless --dry; an absolute pose, home's z included)",
    (
        "routines",
        "compile",
    ): "routines compile GEN --params JSON|FILE|k=v [--tol MM] [--save NAME]  (predicts the tracking error per segment; `--help`: GEN)",
    ("routines", "save"): "routines save NAME --compiled ID",
    ("script", None): "run NAME [--record ID]  (a saved routine: the plate goes home first; the reply is its score)",
    ("sim", "place"): "sim place xy=X,Y  (put the emulated ball there)",
}
BY_HELP = (
    "cal"  # (some forty calibration verbs, the bench owner's: said once by their head, but a stop is always named)
)


def _folded(lines: list[str]) -> str:
    """Command lines as one: words and positionals (flags are `--help`'s), a head said once: `power enable, release; target X Y`."""
    heads: dict[str, list[str]] = {}
    for cli in lines:
        words = list(itertools.takewhile(lambda w: not w.startswith(("[", "--")), cli.split()))
        heads.setdefault(words[0], []).append(" ".join(words[1:]))
    return "; ".join(" ".join(filter(None, (head, ", ".join(filter(None, rest))))) for head, rest in heads.items())


GROUPS = ("moves or powers", "stops (no lease needed)", "reads", "simulated world", "recordings, routines, devices")


def _group(row: dict, reads: set) -> str:
    """What a command does to the machine (GROUPS)."""
    if row.get("stop"):
        return GROUPS[1]
    if row["type"] == "sim":
        return GROUPS[3]
    if row.get("drives"):
        return GROUPS[0]
    return GROUPS[2] if (row["type"], row.get("action")) in reads else GROUPS[4]


def grouped_usage(rows: list[dict]) -> dict:
    """`verbs`: the everyday commands in full (EVERYDAY), then the names of the rest (the hub's verb rows, the HTTP routes of host/tools/routetable.py,
    the client's own), by what each does to the machine."""
    reads = {(v.type, v.action) for v in verbs.rows() if v.observe}
    rest: dict[str, list[str]] = {k: [] for k in GROUPS}
    everyday = []
    for r in (r for r in rows if r.get("cli")):
        if (said := EVERYDAY.get((r["type"], r.get("action")))) is not None:
            everyday.append(said)
        elif r.get("stop") or r["cli"].split()[0] != BY_HELP:
            rest[_group(r, reads)].append(r["cli"])
    rest[GROUPS[2]] += [*(r.cli for r in ROUTES if r.cli), *BUILTIN_USAGE]
    return {
        "everyday": everyday,
        **{k: _folded(v) for k, v in rest.items() if v},
        "calibration": f"reads: {BY_HELP} status, {BY_HELP} history, {BY_HELP} diff A B; the rest: `{BY_HELP} --help`",
        "note": NOTES,
    }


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
        takes = (
            f"{p['lo']:g}..{p['hi']:g}"
            + (f" {p['unit']}" if p["unit"] else "")
            + (" (one, or six)" if p["kind"] == "vec6" else "")
        )
    return f"={_default(p)} [{takes}]"


def generators_help() -> str:
    """Every generator and its parameters with their limits and defaults, from the one catalogue (host/routines/generators)."""
    from host.routines.generators import NOTES, catalogue  # lazy: scipy, ~2 s, only when this help is asked

    lines = [
        "generators (GEN), each parameter as key=default [what it takes]; poses and amplitudes are offsets from home:"
    ]
    for g in catalogue():
        note = NOTES.get(g["name"])
        lines += [
            f"  {g['name']}: {g['doc']}",
            *([f"    {note}"] if note else []),
            *(f"    {p['key']}{_takes(p)}" for p in g["params"]),
        ]
    return "\n".join(lines)


def help_with_generators(sp: argparse.ArgumentParser) -> None:
    """`routines compile --help` ends with `generators_help`."""
    usage = sp.format_help
    sp.format_help = lambda: f"{usage()}\n{generators_help()}\n"


# the verbs whose own result carries a score, by (type, action), and its fields (host/base/tracking.py): a motion's, or a Balance trial's ball
SCORED: dict[tuple[str, str | None], str] = {
    **dict.fromkeys((("move", None), ("stream", None), ("script", None)), tracking.HELP),
    ("mode", None): ballscore.BALL_HELP
    + " `recorded.tracking.track_mm` beside it is the plate's own score (its distance from its setpoint); the ball's distance is `score.ball_mm`.",
}
SCORE_POINTER = "What the fields of result.score mean: `--help --full`."


def listed(row, full: bool) -> dict:
    """A command's line in a listing (`--help`, `<head> --help`): its usage after its words; with --full, its summary's first line."""
    if full:
        text = row.summary.split("\n")[0] if isinstance(row, Verb) else ""
    else:
        text = " ".join((row.cli or "").split()[len(command_words(row.cli or "")) :])
    return (
        {"help": text.replace("%", "%%")} if text else {}
    )  # (argparse %-formats a `help` string, not a `description`)


def about(row, full: bool) -> dict:
    """A command's help: its line in the listing, the verb row's summary at the top of its own --help, and, for the verbs that return one, the score's
    fields (--full; else the line that says where they are)."""
    if not isinstance(row, Verb):
        return listed(row, full)
    lines = row.summary.split("\n")  # (a summary with lines keeps them in its own --help; the listing takes the first)
    score = SCORED.get((row.type, row.action))
    pointer = (
        ballscore.BALL_SHORT if row.type == "mode" else SCORE_POINTER
    )  # (a ball trial is judged by these: plain --help names them)
    epilog = score if full or not score else pointer
    about: dict[str, Any] = {**listed(row, full), "description": row.summary}
    if len(lines) > 1:
        about["description"] = "\n".join(
            textwrap.fill(x, 79, subsequent_indent="  " if x.startswith(("-", " ")) else "") for x in lines
        )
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
    """What a usage error leaves out: a `--flag` where the command takes `k=v`, and the Stop's whole name."""
    if "invalid choice: 'stop'" in message:
        return ". The Stop is `power stop`"
    if "unrecognized arguments: --" in message:
        return ". `<command> --help` lists a command's arguments; where it says k=v they are written `xy=1,2`, not `--at 1,2`"
    return ""
