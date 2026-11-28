"""Every landing at pose 0 checked for a skipped belt tooth (ident/skipwatch.py), from felix, logged.

A landing: legsd holds the legs (on / stopped, no fault, no run under way) all within HOME_TOL of pose 0 (theta 16), having
been away (some leg past LEAVE) since the last check: one check per arrival, not one per poll. Held at pose 0 is where the
baseline's stills were taken (each run of the recordings starts and ends there), so its margin is the widest.

A whole-tooth skip is set right (`--apply`) only when a second still agrees (the same legs, the same teeth): one bad frame
never moves a calibration. Anything else past LIMIT (a crank moved by no whole tooth: on its shaft) is logged for a person.
`lg zero` on a leg that is on brakes the machine first (legsd): it is left stopped, holding, at pose 0.

    uv run python -m ident.skiplanding ~/tmp/sp2/board/skip-baseline.json --rig R [--apply]   log: ~/tmp/sp2/board/skiplog.jsonl
"""

from __future__ import annotations

import argparse
import json
import time
from dataclasses import asdict
from pathlib import Path

import numpy as np

from balance.plant import ASSETS

from . import skipwatch as SW

HOME_TOL, LEAVE = 0.5, 2.0  # deg of theta: at pose 0; away from it
HELD = ("on", "stopped")
BUSY = ("arming", "running", "pausing", "paused")
LOG = Path("~/tmp/sp2/board/skiplog.jsonl").expanduser()


def due(st: dict, armed: bool) -> tuple[bool, bool]:
    """(check now, armed after this status): one check per arrival at pose 0 while held and idle."""
    off = np.abs(np.asarray(st["theta"], float) - 16.0).max()
    if off > LEAVE:
        return False, True
    idle = (st.get("run") or {}).get("phase") not in BUSY and not st.get("fault")
    return (armed and off < HOME_TOL and st.get("state") in HELD and idle), armed


def same_skip(a: SW.Judgement, b: SW.Judgement) -> bool:
    """Both stills see whole-tooth skips on the same legs, by the same teeth."""
    ka, kb = ([SW.teeth(j.e_deg[i]) for i in j.bad] for j in (a, b))
    return bool(a.bad) and a.bad == b.bad and ka == kb and all(ka)


def landing(model: SW.Model, frames: int, apply: bool) -> dict:
    j = SW.judge(model, frames)
    out: dict = {"wall": round(time.time(), 3), "judged": None if j is None else asdict(j), "action": "none"}
    if j is None or not j.trusted or not j.bad:
        out["action"] = "no still" if j is None else ("not judged" if not j.trusted else "ok")
        return out
    out["verdicts"] = {f"id{i + 1}": SW.verdict(j.e_deg[i]) for i in j.bad}
    j2 = SW.judge(model, frames)
    out["second"] = None if j2 is None else asdict(j2)
    if j2 is None or not same_skip(j, j2):
        out["action"] = "flagged: for a person (not whole teeth, or a second still disagrees)"
    elif not apply:
        out["action"] = "skip: not applied (--apply off)"
    else:
        out["action"] = "applied"
        out["lg"] = {c: SW.lg(c.removeprefix("lg ")) for c in j2.cmds}
    return out


def run(model: SW.Model, frames: int, apply: bool, poll: float = 0.5) -> None:
    armed, down = True, False
    while True:
        try:
            st = SW._get(SW.LEGSD + "/api/status")
            fire, armed = due(st, armed)
            down = False
            if fire:
                rec = landing(model, frames, apply)
                armed = rec["action"] == "no still"  # a still not found: try again while it stays
                with LOG.open("a") as f:
                    f.write(json.dumps(rec) + "\n")
                print(time.strftime("%H:%M:%S"), rec["action"], rec.get("verdicts", ""), flush=True)
        except OSError as e:  # legsd or camd restarting: wait, keep the arming
            if not down:
                print(time.strftime("%H:%M:%S"), f"unreachable: {e}", flush=True)
            down = True
            time.sleep(5)
        time.sleep(poll)


def main() -> None:
    ap = argparse.ArgumentParser(description=(__doc__ or "").split("\n\n")[0])
    ap.add_argument("baseline", type=Path)
    ap.add_argument("--rig", type=Path, default=ASSETS / "rig.json")
    ap.add_argument("--frames", type=int, default=8)
    ap.add_argument("--apply", action="store_true", help="set a confirmed whole-tooth skip right with `lg zero`")
    a = ap.parse_args()
    model = SW.Model(json.loads(a.rig.read_text()), SW.Baseline.load(a.baseline))
    print(f"skiplanding: {a.baseline}, apply {a.apply}, log {LOG}", flush=True)
    run(model, a.frames, a.apply)


if __name__ == "__main__":
    main()
