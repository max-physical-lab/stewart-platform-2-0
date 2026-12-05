"""The wiring check's motion tier: does each leg's command still move that leg, the right way, under the CURRENT calibration?

The plate is moved to one probe pose (host/cal/legmap_pose.py, the platform's legmap probe) and back home, seen by the marker camera, and
the recording is analysed as the legmap step does (ident/step_homing.py analyse_legmap_probe). Relative to the CONFIG in force, a correct
wiring gives leg_of_address == [0..5] and sign == +1 for every leg. Nothing is written: no calibration rev, no runs/ analysis file.

Run it on the hub's own host (felix for the REAL hub): the recorded tape is read from that host's state directory, not over the link.
Before any move it runs the no-motion `cal wiring` and refuses unless every failing line is one the motion tier resolves
(wiring.resolved_by_motion: a landing line whose drive answers, and the encoders' stillness); those are carried as warnings.

    uv run python -m ident.wiring_motion --hub emu:<port>|sim|real|URL [--out DIR]

Exit 0: every line passes. 1: a line fails (named by ID and leg). 2: refused, nothing moved (a line that makes a move unsafe fails, the
hub does not allow Enable, or the calibration has no legmap).
"""

from __future__ import annotations

import argparse
import json
import sys
import tempfile
import time
import uuid
from pathlib import Path

import numpy as np

from host import client as hc
from host.client.cli import hub_url
from host.calrun import calmarks
from host.calrun.calrecord import CAM_DWELL, CAM_MOVE
from host.calrun.wiring import LANDING_SUFFIX, line, resolved_by_motion
from host.cal import legmap_pose
from host.cal.calibrate import HOME
from host.base.refused import Refused
from host.served import realrecord

PASS, FAIL, REFUSED = 0, 1, 2
TAPE = "wiring_motion"  # a name of its own per run: the bring-up's legmap_probe tape is not overwritten, and a rerun is not refused


def compare(values: dict, legmap, checks=()) -> list[dict]:
    """The lines of one analysed probe (analyse_legmap_probe's values) against the calibration's legmap (1-based IDs, leg order).

    A leg passes when its command moves that leg (leg_of_address[i] == i) with sign +1. A command that moved another leg j names the two
    IDs as swapped; a sign -1 names the ID that turns its leg the wrong way. Every check of the analysis (the board in view, the margin,
    each command matching its leg's camera change) is a line of its own: a probe the camera does not explain passes no leg."""
    lines = [line(c.name, c.ok, c.value, c.limit, c.note, warn=c.warn) for c in checks]
    legs, signs = values.get("leg_of_address"), values.get("sign_of_address")
    if legs is None or signs is None:
        return lines + [line("probe analysed", False, "no legmap", "the probe's six legs", "the probe did not separate the legs: board in view? re-run")]
    for i, ident in enumerate(legmap):
        j, s = int(legs[i]), int(signs[i])
        name = f"leg {i} (ID {ident})"
        if j != i:
            lines.append(
                line(name, False, f"its command moved leg {j}", f"moves leg {i}", f"IDs {ident} and {legmap[j]} are swapped (their CAN pigtails or ID settings), or the calibration's legmap is wrong")
            )
        elif s != 1:
            lines.append(line(name, False, "sign -1", "sign +1", f"ID {ident} turns leg {i} the wrong way: the motor's phase wiring or the calibration's sign"))
        else:
            lines.append(line(name, True, "moves its leg, sign +1", "moves its leg, sign +1"))
    if any("(margin)" in c.name for c in checks):  # (the analysis' own margin line stands)
        return lines
    margin = float(values.get("margin", 0.0))
    lines.append(line("probe margin", margin >= legmap_pose.MARGIN_MIN, f"{margin:.2f}", f">= {legmap_pose.MARGIN_MIN}", "the probe did not separate the legs: board in view? re-run"))
    return lines


def _doc(x: object) -> dict:
    """A verb's reply as a dict (cal.* reads answer a document)."""
    assert isinstance(x, dict), x
    return x


def gate(lines: list[dict]) -> tuple[list[dict], list[dict]]:
    """(blocking, carried): the failing lines that refuse a move, and the failing lines the motion tier resolves (wiring.resolved_by_motion),
    carried as warnings. A landing line is carried only when its drive's own line passed: a silent drive fails both, and refuses."""
    passing = {x["name"] for x in lines if x["ok"]}
    blocking, carried = [], []
    for x in lines:
        if x["ok"]:
            continue
        drive = x["name"][: -len(LANDING_SUFFIX)] if x["name"].endswith(LANDING_SUFFIX) else x["name"]
        if resolved_by_motion(x["name"]) and (drive == x["name"] or drive in passing):
            carried.append({**x, "ok": True, "warn": True, "name": f"carried over (the motion tier resolves it): {x['name']}"})
        else:
            blocking.append(x)
    return blocking, carried


def _log(path: Path, what: str) -> None:
    with path.open("a", encoding="utf-8") as f:
        f.write(f"{time.strftime('%H:%M:%S')} {what}\n")


ERRORS = (Refused, TimeoutError, ConnectionError, RuntimeError, ValueError, OSError, KeyError)  # what a hub's verb or frame raises
RELEASE_TRIES = 3  # a refused or unconfirmed release is asked again (a crank still settling refuses it); then the run FAILs, saying so


def _release(cl, log: Path) -> dict:
    """Release the drives and see the machine off; never raises (it runs in a finally, after whatever ended the probe). Its line."""
    why = ""
    for k in range(RELEASE_TRIES):
        _log(log, f"release (try {k + 1})")
        try:
            cl.power("release", 30.0)
            if cl.wait_for(lambda f: f["host"]["power"]["state"] == "off", 10.0):
                return line("released", True, "off", "off")
            why = f"state {cl.frame()['host']['power']['state']}"
        except ERRORS as e:  # (a refusal, a timeout, a closed link: each is asked again)
            why = f"{type(e).__name__}: {e}"
    _log(log, f"release NOT confirmed: {why}")
    return line("released", False, why, "off", "the drives may still be on: Stop or release from the page, then look at the machine")


def run(url: str, out: Path, timeout: float = 30.0) -> tuple[list[dict], int]:
    """The motion tier against the hub at `url`: (lines, exit code). Writes only under `out` (the collected probe and energized.log)."""
    from ident.ctx import Ctx  # lazy: the analysis loads the camera and the IK
    from ident.step_homing import analyse_legmap_probe  # lazy: defers numba

    out.mkdir(parents=True, exist_ok=True)
    log = out / "energized.log"
    cl = hc.Client(url, timeout=timeout, who="wiring-motion")
    try:
        no_motion = _doc(cl.ask({"type": "cal", "action": "wiring"}, timeout=30.0))
        if not isinstance(no_motion.get("lines"), list):  # (fail closed: no lines is no check)
            return [line("no-motion check", False, "no lines", "the cal wiring lines", "the hub's cal wiring answered no lines")], REFUSED
        blocking, carried = gate(no_motion["lines"])
        if blocking:
            return blocking + [line("refused", False, "not moved", "no line that makes a move unsafe fails", "fix the failing lines above, then run again")], REFUSED
        status = _doc(cl.ask({"type": "cal", "action": "status"}))
        legmap, rev = status.get("legmap"), status.get("rev")
        if legmap is None:
            return [line("calibration legmap", False, "none", "a legmap in the calibration file", "run the bring-up step that writes it")], REFUSED
        name = f"{TAPE}_{uuid.uuid4().hex[:8]}"
        probe = legmap_pose.probe_pose(_ik(), HOME, legmap_pose.SIGMA_RAD)  # (before the claim: a pose it cannot reach refuses, nothing moved)
        offsets = [[0.0] * 6, (np.asarray(probe, float) - HOME).tolist()]
        cl.claim()
        if not cl.wait_for(lambda f: (f.get("power_can") or {}).get("enable") is None, 60.0):
            return [line("power", False, cl.frame().get("power_can"), "enable allowed", "the hub refuses Enable: see the frame's power_can")], REFUSED
        # from the enable on, the drives may be on: every way out (a refusal, a timeout, Ctrl-C) goes through the release, which never
        # raises; a failure after the enable is a FAIL of this run (something may have moved), not a refusal
        failed: dict | None = None
        try:
            _log(log, "enable (one probe pose, camera on)")
            cl.power("enable", 30.0)
            _log(log, f"record {name} (pose-hold, {len(offsets)} poses)")
            cl.record(name, "pose-hold", poses=offsets, dwell=CAM_DWELL, move=CAM_MOVE)
            ended = cl.wait_recorded(name, 180.0).get("ended")
            if ended != "done":
                failed = line("probe ran to its end", False, ended, "done", "the probe was cut short (a Stop, a refusal): its tape is not analysed")
        except ERRORS as e:
            failed = line("probe ran to its end", False, f"{type(e).__name__}: {e}", "done", "the probe did not complete: see energized.log")
        finally:
            released = _release(cl, log)
        if failed is not None or not released["ok"]:
            return carried + [x for x in (failed, released) if x is not None], FAIL
        npz = calmarks.collect_holds(str(realrecord.tape_path(name)), out / f"{name}.npz")
        o = analyse_legmap_probe(Ctx(dir=out, mode="real", cal=None), npz)  # type: ignore[arg-type]  # cal=None: no calibration read here
        lines = carried + [released] + compare(o.values, legmap, o.checks)
        after = _doc(cl.ask({"type": "cal", "action": "status"})).get("rev")
        lines.append(line("calibration unchanged", after == rev, f"rev {after}", f"rev {rev}", "the motion tier must write nothing"))
    finally:
        cl.close()
    return lines, PASS if all(x["ok"] for x in lines) else FAIL


def _ik():
    from core.rig import rig_of  # lazy: the served rig
    from kin.crank import CrankIK  # lazy: defers numba

    return CrankIK(rig_of())


def _show(lines: list[dict]) -> None:
    for x in lines:
        tag = "pass" if x["ok"] else "FAIL"
        print(f"{tag}  {x['name']}  [{x['value']} | expect {x['expect']}]" + (f"  check: {x['wire']}" if not x["ok"] and x["wire"] else ""))


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=(__doc__ or "").split("\n")[0])
    ap.add_argument("--hub", required=True, help="sim | emu:<port> | real | URL (no default: a real hub is named on purpose)")
    ap.add_argument("--out", type=Path, default=None, help="scratch dir for the collected probe and energized.log (default: a temp dir)")
    ap.add_argument("--timeout", type=float, default=30.0)
    ns = ap.parse_args(argv)
    out = ns.out or Path(tempfile.mkdtemp(prefix="wiring-motion-"))
    try:
        lines, code = run(hub_url(ns.hub), out, ns.timeout)
    except (ConnectionError, TimeoutError, RuntimeError, Refused, ValueError) as e:  # (raised before the enable: run turns any after it into a FAIL)
        print(f"refused: {e}", file=sys.stderr)
        return REFUSED
    _show(lines)
    print(json.dumps({"out": str(out), "exit": code}), file=sys.stderr)
    return code


if __name__ == "__main__":
    raise SystemExit(main())
