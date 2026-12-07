"""The bring-up's step hooks: each step's `--sim` recording and its analysis, resolved by name from ident/<module>.py.

The step list itself (what each step is, its gate) is host/cal/bringup_steps.py, where the host reads it without this module. The
hooks are resolved on first use, so `status` / `next` never load the sim stack.
"""

from __future__ import annotations

import importlib
from functools import partial

from host.cal.bringup_steps import STEPS

# the analyser module (ident/<module>.py) that records and analyses each step: ident's concern, kept out of the host's step list
MODULE = {
    "can": "step_can",
    "h5": "step_can",
    "legmap": "step_homing",
    "homing": "step_homing",
    "level": "step_level",
    "level-final": "step_level",
    "servo": "step_drive",
    "latency": "step_drive",
    "camera": "step_camera",
    "validate": "step_validate",
}


def hooks(step: str):
    """(record, analyse): `record(ctx)` makes the --sim recording, `analyse(ctx) -> Outcome` reads runs/ either way."""
    mod = importlib.import_module(f"ident.{MODULE[step]}")
    if step in ("level", "level-final"):
        return partial(mod.record_level, step=step), partial(mod.analyse_level, step=step)
    return getattr(mod, f"record_{step}"), getattr(mod, f"analyse_{step}")


def runbook_md() -> str:
    rows = ["| # | Step (CLI) | Gate | Human does | [open] / user's call |", "|---|---|---|---|---|"]
    for i, s in enumerate(STEPS, 1):
        rows.append(f"| {i} | `{s.id}` {s.title} ({s.doc}) | {s.gate} | {s.human} | {s.open or '—'} |")
    return "\n".join(rows)
