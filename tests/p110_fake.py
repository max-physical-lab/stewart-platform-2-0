"""The P1.10 runner's fakes (shared by tests/test_p110_runner.py and tests/test_p110_probe.py): scripted frames and hub answers, time injected."""

from __future__ import annotations

import importlib
import io
import json
import math
import sys
from pathlib import Path


TOOLS = Path(__file__).resolve().parent.parent / "tools"
sys.path.insert(0, str(TOOLS))
G = importlib.import_module("p110_gates")  # tools/ is not a package: loaded by path
R = importlib.import_module("p110_runner")


def frame(state="off", fault="", bad=0, q=None, qt=None, gap=0.1):
    q = [0.0] * 6 if q is None else q
    return {"host": {"power": {"state": state, "fault": fault, "drives": [], "clearable": False}, "q": q,
                     "qTarget": q if qt is None else qt, "link": {"bad": bad, "max_gap": gap}}}


class Hub:
    """Scripted host.client answers, keyed by the first verb word; `frames` is a list consumed in order (the last one repeats)."""

    def __init__(self, frames=None, hello=None, cal=None, diff=None):
        self.frames = list(frames or [frame()])
        self.hello_doc = hello or {"kind": "emu", "rig": "crank-level", "machineInfo": {"calibration": {"legacy": True}}}
        self.cal = cal or {"rev": 5, "turns": [0] * 6}
        self.diff_doc = diff or {}
        self.calls: list[list[str]] = []
        self.zero_calls: list[list[str]] = []

    def __call__(self, args: list[str]) -> dict:
        self.calls.append(args)
        if args == ["frame"]:
            return self.frames.pop(0) if len(self.frames) > 1 else self.frames[0]
        if args == ["hello"]:
            return self.hello_doc
        if args[:2] == ["cal", "status"]:
            return self.cal
        if args[:2] == ["cal", "diff"]:
            return self.diff_doc
        if args[:2] == ["legs", "move"]:
            return {"moved": args[2:4]}
        if args[:2] == ["cal", "zero"]:
            self.zero_calls.append(args)
            self.cal = {**self.cal, "rev": self.cal["rev"] + 2}  # the write: rev +2
            return {"written": True}
        raise AssertionError(f"unexpected hub call {args}")


def env(hub: Hub, machine="emu", exec_felix=None, t=None):
    clock = {"t": 0.0}

    def now():
        clock["t"] += 0.5
        return clock["t"] if t is None else t

    return R.Env(machine, "emu:9999" if machine == "emu" else "real", "~/deploy/real",
                 exec_felix or (lambda cmd: (0, "")), hub, sleep=lambda s: None, now=now)


def go(e, state_path: Path, cont=None, stop_at=None):
    out = io.StringIO()
    rc = R.run(e, R.load_state(state_path), state_path, cont, out)
    return rc, out.getvalue()
