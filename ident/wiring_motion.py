"""The wiring check's motion tier: does each leg's command still move that leg, the right way, under the CURRENT calibration?

The plate is moved to one probe pose (host/cal/legmap_pose.py, the platform's legmap probe) and back home, seen by the marker camera, and
the recording is analysed (`analyse_probe`). Relative to the CONFIG in force, a correct
wiring gives leg_of_address == [0..5] and sign == +1 for every leg. Nothing is written: no calibration rev, no runs/ analysis file.

Run it on the hub's own host (felix for the REAL hub): the recorded tape is read from that host's state directory, not over the link.
Before any move it runs the no-motion `cal wiring` and refuses unless every failing line is one the motion tier resolves
(wiring.resolved_by_motion: a last-rest line whose drive answers, and the encoders' stillness); those are carried as warnings.

    uv run python -m ident.wiring_motion --hub emu:<port>|sim|real|URL [--out DIR]

Exit 0: every line passes. 1: a line fails (named by ID and leg). 2: refused, nothing moved (a line that makes a move unsafe fails, the
hub does not allow Enable or refuses it while the machine stays off, or the calibration has no legmap).
"""

from __future__ import annotations

import argparse
import json
import sys
import tempfile
import time
import uuid
from pathlib import Path

import aiohttp
import numpy as np

from host import client as hc
from host.client.cli import hub_url
from host.calrun import calmarks
from host.calrun.calroutine import holds
from host.calrun.wiring import REST_SUFFIX, line, resolved_by_motion
from host.cal import legmap_pose
from host.cal.calfile import Outcome
from hwc.serve.refused import Refused
from hwc.motor.linkvocab import MOVING
from host.served import runbundle
from space.scene import home_pose

PASS, FAIL, REFUSED = 0, 1, 2
TAPE = "wiring_motion"  # a name of its own per run: a rerun is not refused
DWELL, MOVE = 2.0, 1.5  # s held at each pose and of each move there


def compare(values: dict, legmap, checks=()) -> list[dict]:
    """The lines of one analysed probe (`analyse_probe`'s values) against the calibration's legmap (1-based IDs, leg order).

    A leg passes when its command moves that leg (leg_of_address[i] == i) with sign +1. A command that moved another leg j names the two
    IDs as swapped; a sign -1 names the ID that turns its leg the wrong way. Every check of the analysis (the board in view, the margin,
    each command matching its leg's camera change) is a line of its own: a probe the camera does not explain passes no leg."""
    lines = [line(c.name, c.ok, c.value, c.limit, c.note, warn=c.warn) for c in checks]
    legs, signs = values.get("leg_of_address"), values.get("sign_of_address")
    if legs is None or signs is None:
        return lines + [
            line(
                "probe analysed",
                False,
                "no legmap",
                "the probe's six legs",
                "the probe did not separate the legs: board in view? re-run",
            )
        ]
    for i, ident in enumerate(legmap):
        j, s = int(legs[i]), int(signs[i])
        name = f"leg {i} (ID {ident})"
        if j != i:
            lines.append(
                line(
                    name,
                    False,
                    f"its command moved leg {j}",
                    f"moves leg {i}",
                    f"IDs {ident} and {legmap[j]} are swapped (their CAN pigtails or ID settings), or the calibration's legmap is wrong",
                )
            )
        elif s != 1:
            lines.append(
                line(
                    name,
                    False,
                    "sign -1",
                    "sign +1",
                    f"ID {ident} turns leg {i} the wrong way: the motor's phase wiring or the calibration's sign",
                )
            )
        else:
            lines.append(line(name, True, "moves its leg, sign +1", "moves its leg, sign +1"))
    if any("(margin)" in c.name for c in checks):  # (the analysis' own margin line stands)
        return lines
    margin = float(values.get("margin", 0.0))
    lines.append(
        line(
            "probe margin",
            margin >= legmap_pose.MARGIN_MIN,
            f"{margin:.2f}",
            f">= {legmap_pose.MARGIN_MIN}",
            "the probe did not separate the legs: board in view? re-run",
        )
    )
    return lines


def _doc(x: object) -> dict:
    """A verb's reply as a dict (cal.* reads answer a document)."""
    assert isinstance(x, dict), x
    return x


def gate(lines: list[dict]) -> tuple[list[dict], list[dict]]:
    """(blocking, carried): the failing lines that refuse a move, and the failing lines the motion tier resolves (wiring.resolved_by_motion),
    carried as warnings. A last-rest line is carried only when its drive's own line passed: a silent drive fails both, and refuses."""
    passing = {x["name"] for x in lines if x["ok"]}
    blocking, carried = [], []
    for x in lines:
        if x["ok"]:
            continue
        drive = x["name"][: -len(REST_SUFFIX)] if x["name"].endswith(REST_SUFFIX) else x["name"]
        if resolved_by_motion(x["name"]) and (drive == x["name"] or drive in passing):
            carried.append(
                {**x, "ok": True, "warn": True, "name": f"carried over (the motion tier resolves it): {x['name']}"}
            )
        else:
            blocking.append(x)
    return blocking, carried


def _log(path: Path, what: str) -> None:
    """A line of energized.log; a log that cannot be written (a full disk, a removed dir) stops nothing (the release runs after it)."""
    try:
        with path.open("a", encoding="utf-8") as f:
            f.write(f"{time.strftime('%H:%M:%S')} {what}\n")
    except OSError:
        pass


# what a hub's verb, frame or socket raises (aiohttp's ClientError: a send on a closed websocket)
ERRORS = (Refused, TimeoutError, ConnectionError, RuntimeError, ValueError, OSError, KeyError, aiohttp.ClientError)
RELEASE_TRIES = 3  # release tries in all, a second apart (one that raised in the client, refused as moving, or off then fault); then FAIL
# s: off must hold this long to count. The firmware says off at once and sends each drive F3 0 FW_RELEASE_AFTER + FW_SETTLE (0.06 s)
# later; a drive still running then turns the machine back on, in fault (firmware/g474/core/fw_power.c released)
OFF_HOLD = 0.5
REST_FRAMES = 3  # fresh frames in a row that allow a release: the Stop's own braking moves the cranks after the frame that says stopped
SETTLED = (
    "off",
    "on",
    "stopped",
    "fault",
)  # the states a release is decided from (enabling, clearing, booting end in one of them)
UNTOUCHED = (
    "off, nothing sent"  # the released line's value when the machine was off before any release: nothing was let go
)


def _state(cl) -> str:
    return cl.frame(fresh=True)["host"]["power"]["state"]


def _release_can(cl) -> str | None:
    """frame.power_can.release on a fresh frame: None, may; a code (host/safety/powerrules.py), may not."""
    return (cl.frame(fresh=True).get("power_can") or {}).get("release")


def _at_rest(cl, timeout: float) -> bool:
    """Until REST_FRAMES fresh frames in a row allow a release (the hub refuses one while a crank moves); False after `timeout` s."""
    end, run = time.monotonic() + timeout, 0
    while time.monotonic() < end:
        run = run + 1 if _release_can(cl) is None else 0
        if run >= REST_FRAMES:
            return True
    return False


def _release_once(cl, log: Path, k: int) -> tuple[dict | None, str, bool]:
    """One try: (its line when it settles the release, why not, whether to try again). A state on its way (enabling, clearing, booting)
    is waited out first. Off, and still off OFF_HOLD later: released, nothing sent (UNTOUCHED, on the first try). On: Stop first, so the cranks come to rest; stopped or
    in fault: the firmware releases from there (a Stop is refused, or never leaves a trip fault). Off that turns into fault (a drive
    refused F3 0) is tried again: the firmware releases from fault. A release refused as moving (the firmware's and the host rule's words for it,
    linkvocab.MOVING) is tried again; another refusal is not: it may ask the person to confirm (a G474 flashed before #678, over
    legs with no crank angle), which a retry would give for them."""
    cl.wait(SETTLED, 10.0)
    if (
        st := _state(cl)
    ) == "off":  # (held OFF_HOLD too: an Enable the board took without a reply shows as enabling or on by then)
        time.sleep(OFF_HOLD)
        if (st := _state(cl)) == "off":
            return line("released", True, UNTOUCHED if k == 0 else "off", "off"), "", False
        return None, f"off, then {st}", True
    _log(log, f"release from {st} (try {k + 1})")
    if st == "on":
        cl.power("stop", 10.0)
    _at_rest(cl, 10.0)
    try:
        cl.power("release")
    except Refused as e:
        return None, f"Refused: {e}", MOVING in str(e)
    if not cl.wait_for(lambda f: f["host"]["power"]["state"] == "off", 10.0):
        return None, f"state {_state(cl)}", True
    time.sleep(OFF_HOLD)
    if (s := _state(cl)) == "off":
        return line("released", True, "off", "off"), "", False
    return None, f"off, then {s}", True


def _release(cl, log: Path) -> dict:
    """Release the drives and see the machine stay off: its line. Never raises (it runs in a finally, after whatever ended the probe; a
    Ctrl-C during it is one failed try)."""
    why = ""
    for k in range(RELEASE_TRIES):
        try:
            if k:
                time.sleep(1.0)
            done, why, again = _release_once(cl, log, k)
            if done is not None:
                return done
        except (Exception, KeyboardInterrupt) as e:  # noqa: BLE001 it runs in a finally: a timeout, a closed link, Ctrl-C or anything unforeseen is one failed try, said in the line
            why, again = f"{type(e).__name__}: {e}", True
        if not again:
            break
    _log(log, f"release NOT confirmed: {why}")
    return line(
        "released",
        False,
        why,
        "off",
        "the drives may still be on: Stop or release from the page, then look at the machine",
    )


def _energized(cl, log: Path, name: str, offsets) -> tuple[dict | None, dict | None, dict]:
    """Enable, record the probe, release: (refused, failed, released), each a line or None.

    From the enable on, the drives may be on: every way out (a timeout, a closed link, Ctrl-C) goes through the release, which never
    raises; a failure after the enable is a FAIL of the run (something may have moved), not a refusal. An Enable the hub refuses turned
    nothing on: a refusal (the release then finds the machine off)."""
    failed = refused = None
    try:
        _log(log, "enable (one probe pose, camera on)")
        try:
            cl.power("enable", 30.0)
        except Refused as e:
            refused = line("enable", False, f"Refused: {e}", "enabled", "the hub refused Enable: nothing moved")
        if refused is None:
            _log(log, f"record {name} (a waypoints routine, {len(offsets)} poses)")
            cl.record(name, "routine", routine=cl.save_routine("legmap", "waypoints", holds(offsets, DWELL, MOVE)))
            ended = cl.wait_recorded(name, 180.0).get("ended")
            if ended != "done":
                failed = line(
                    "probe ran to its end",
                    False,
                    ended,
                    "done",
                    "the probe was cut short (a Stop, a refusal): its tape is not analysed",
                )
    except (*ERRORS, KeyboardInterrupt) as e:
        failed = line(
            "probe ran to its end",
            False,
            f"{type(e).__name__}: {e}",
            "done",
            "the probe did not complete: see energized.log",
        )
    finally:
        released = _release(cl, log)
    return refused, failed, released


def _cut(
    carried: list[dict], refused: dict | None, failed: dict | None, released: dict
) -> tuple[list[dict], int] | None:
    """The run's end when the probe is not analysed: a refused Enable on a machine that was off, so nothing was let go (REFUSED);
    anything else that went wrong, a refused Enable whose release let a held plate go included (FAIL); None: analyse it."""
    if refused is not None and failed is None and released["value"] == UNTOUCHED:
        return carried + [refused], REFUSED
    if refused is not None or failed is not None or not released["ok"]:
        return carried + [x for x in (refused, failed, released) if x is not None], FAIL
    return None


def run(url: str, out: Path, timeout: float = 30.0) -> tuple[list[dict], int]:
    """The motion tier against the hub at `url`: (lines, exit code). Writes only under `out` (the collected probe and energized.log)."""
    out.mkdir(parents=True, exist_ok=True)
    log = out / "energized.log"
    cl = hc.Client(url, timeout=timeout, who="wiring-motion")
    try:
        no_motion = _doc(cl.ask({"type": "cal", "action": "wiring"}, timeout=30.0))
        if (
            not isinstance(no_motion.get("lines"), list) or not no_motion["lines"]
        ):  # (fail closed: no lines is no check)
            return [
                line(
                    "no-motion check",
                    False,
                    "no lines",
                    "the cal wiring lines",
                    "the hub's cal wiring answered no lines",
                )
            ], REFUSED
        blocking, carried = gate(no_motion["lines"])
        if blocking:
            return blocking + [
                line(
                    "refused",
                    False,
                    "not moved",
                    "no line that makes a move unsafe fails",
                    "fix the failing lines above, then run again",
                )
            ], REFUSED
        status = _doc(cl.ask({"type": "cal", "action": "status"}))
        legmap, rev = status.get("legmap"), status.get("rev")
        if legmap is None:
            return [
                line(
                    "calibration legmap",
                    False,
                    "none",
                    "a legmap in the calibration file",
                    "write it into the file by hand (docs/bringup.md §1.2)",
                )
            ], REFUSED
        name = f"{TAPE}_{uuid.uuid4().hex[:8]}"
        home = home_pose()
        probe = legmap_pose.probe_pose(
            probe_ik(), home, legmap_pose.SIGMA_RAD
        )  # (before the claim: a pose it cannot reach refuses, nothing moved)
        offsets = [[0.0] * 6, (np.asarray(probe, float) - home).tolist()]
        cl.claim()
        if not cl.wait_for(lambda f: (f.get("power_can") or {}).get("enable") is None, 60.0):
            return [
                line(
                    "power",
                    False,
                    cl.frame().get("power_can"),
                    "enable allowed",
                    "the hub refuses Enable: see the frame's power_can",
                )
            ], REFUSED
        refused, failed, released = _energized(cl, log, name, offsets)
        if (cut := _cut(carried, refused, failed, released)) is not None:
            return cut
        lines = carried + [released] + _analysed(cl, name, out, legmap, rev)
    finally:
        cl.close()
    return lines, PASS if all(x["ok"] for x in lines) else FAIL


def _analysed(cl, name: str, out: Path, legmap, rev) -> list[dict]:
    """The probe's lines (after the release: whatever goes wrong here is a FAIL line, not a refusal: the machine moved)."""
    try:
        npz = calmarks.collect_holds(str(runbundle.tape_file(name)), out / f"{name}.npz")
        o = analyse_probe(npz)
        lines = compare(o.values, legmap, o.checks)
        after = _doc(cl.ask({"type": "cal", "action": "status"})).get("rev")
    except Exception as e:  # noqa: BLE001 the machine has moved: any error reading its probe is this run's FAIL, said as a line
        return [
            line(
                "probe analysed",
                False,
                f"{type(e).__name__}: {e}",
                "the probe's lines",
                "the tape could not be read or analysed: see the out dir",
            )
        ]
    return lines + [
        line("calibration unchanged", after == rev, f"rev {after}", f"rev {rev}", "the motion tier must write nothing")
    ]


def analyse_probe(path) -> Outcome:
    """The probe's one pose move: the commanded crank changes per index and the camera's physical ones, matched by assignment; the margin
    says whether the match is separated."""
    from core.rig import rig_of  # lazy: the served rig
    from host.sense.marker import pose_from_pixels  # lazy: defers cv2/numba
    from hw.camera import Camera  # lazy: defers numba

    d = np.load(path)
    poses, px = d["poses"], d["px"]
    ik, cam = probe_ik(), Camera(rig_of())
    o = Outcome()
    seen = np.isfinite(px).sum(axis=(1, 2)) >= 6
    o.check(
        "board in view at both poses",
        int(seen.sum()),
        "== 2",
        bool(seen.all()),
        note="the board must be in view at home and at the probe",
    )
    if not seen.all():
        return o
    home = pose_from_pixels(px[0], cam, None, poses[0])[0]
    probe = pose_from_pixels(px[1], cam, None, poses[1])[0]
    dq_cmd = legmap_pose.dq_of(ik, poses[1], poses[0])
    dq_obs = legmap_pose.dq_of(ik, probe, home)
    limit = f">= {legmap_pose.MARGIN_MIN}"
    try:
        perm, margin = legmap_pose.assign(dq_cmd, dq_obs, legmap_pose.SIGMA_RAD)
    except ValueError as e:
        o.check("the probe separates the six legs", 0, limit, False, note=str(e))
        return o
    o.check("the probe separates the six legs (margin)", round(margin, 3), limit, margin >= legmap_pose.MARGIN_MIN)
    resid = float(np.abs(dq_cmd - dq_obs[perm]).max() / legmap_pose.SIGMA_RAD)
    o.check("each command matches its leg's camera change (sigma)", round(resid, 2), "<= 6", resid <= 6)
    signs = [int(np.sign(dq_cmd[i]) == np.sign(dq_obs[perm[i]])) * 2 - 1 for i in range(6)]
    o.values = {"leg_of_address": [int(p) for p in perm], "sign_of_address": signs, "margin": margin}
    return o


def probe_ik():
    from core.rig import rig_of  # lazy: the served rig
    from kin.crank import CrankIK  # lazy: defers numba

    return CrankIK(rig_of())


def _show(lines: list[dict]) -> None:
    for x in lines:
        tag = "pass" if x["ok"] else "FAIL"
        print(
            f"{tag}  {x['name']}  [{x['value']} | expect {x['expect']}]"
            + (f"  check: {x['wire']}" if not x["ok"] and x["wire"] else "")
        )


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=(__doc__ or "").split("\n")[0])
    ap.add_argument(
        "--hub", required=True, help="sim | emu:<port> | real | URL (no default: a real hub is named on purpose)"
    )
    ap.add_argument(
        "--out",
        type=Path,
        default=None,
        help="scratch dir for the collected probe and energized.log (default: a temp dir)",
    )
    ap.add_argument("--timeout", type=float, default=30.0)
    ns = ap.parse_args(argv)
    out = ns.out or Path(tempfile.mkdtemp(prefix="wiring-motion-"))
    try:
        lines, code = run(hub_url(ns.hub), out, ns.timeout)
    except (
        ConnectionError,
        TimeoutError,
        RuntimeError,
        Refused,
        ValueError,
    ) as e:  # (raised before the enable: run turns any after it into a FAIL)
        print(f"refused: {e}", file=sys.stderr)
        return REFUSED
    _show(lines)
    print(json.dumps({"out": str(out), "exit": code}), file=sys.stderr)
    return code


if __name__ == "__main__":
    raise SystemExit(main())
