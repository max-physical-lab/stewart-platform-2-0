"""What the client's --help and `verbs` say that no verb row does: the HTTP routes, the client's own commands, the generators' parameters."""

from __future__ import annotations

import argparse
import json

from host.tools.routetable import ROUTES

BUILTIN_USAGE = (
    "status",
    "watch [SECS]",
    "wait on|off|stopped|fault|ball_at_rest",
    "frame",
    "hello [--full]",
    "verbs [--full]",
)  # (the commands that are not hub verbs: cli.py parser)


STATUS_HELP = "the machine as an agent needs it: t (the machine's own clock, s; slower than wall time under load), power and its way back, mode, pose [x y z mm, roll pitch yaw deg], driver (the lease holder's session number, null = nobody), lease (only while another page holds it: who it is, what it runs and the way past it), drives (only when they differ: one per leg 0-5), what is under way"


def usage_lines(rows: list[dict]) -> list[str]:
    """Every command's usage line: the hub's verb rows, the HTTP routes (`runs get NAME`, ...: host/tools/routetable.py), the client's own."""
    return [*(r["cli"] for r in rows if r.get("cli")), *(r.cli for r in ROUTES if r.cli), *BUILTIN_USAGE]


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
