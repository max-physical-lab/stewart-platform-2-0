"""The bring-up's steps in the order of docs/bringup.md: what each is, its gate, what the human does, what is open; and the order's
dependencies and the host keys each step derives.

This is the single source of the step list: STEP_IDS, DEPENDS and PRODUCES are derived here and imported everywhere else
(host/cal/calfile.py, ident/bringup.py, ident/steps.py). The host reads it without the sim stack, so it lives below ident.
"""

from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class Step:
    id: str
    title: str
    doc: str  # docs/bringup.md section
    gate: str  # the acceptance, in a line
    human: str  # what the human does (the recording; on --real it is theirs)
    open: str  # the user's call / [open] item, or ""


STEPS = (
    Step(
        "can",
        "Wiring and CAN check",
        "§1",
        "state off/on, no fault, no tripped drive, 6 reads, encoders repeat <= 0.05 deg, 6 distinct addresses, TEC = REC = 0",
        "Supply on, plate on its blocks; poll the Machine for 0.5 s (`poll_can`) with TEC/REC and the drive addresses.",
        "CAN address <-> leg is wiring (step 3 measures it)",
    ),
    Step(
        "h5",
        "H5: power-off back-drive test",
        "§1.1, §9 H5",
        ">= 10 repeats, the plate fell (>= 2 deg of crank), landing spread <= 1 deg (warn to 5.6, the half window)",
        "Hand on the supply: home, record 0x35, release the drives, wait, record again; 10 times; if it did not fall, hold it an hour (creep).",
        "Homing A vs B / D / E and the blocks' design (H4) are the user's",
    ),
    Step(
        "legmap",
        "Leg mapping and direction",
        "§1",
        "+3 and -3 deg name the same leg and sign for every address, 6 distinct legs, cos >= 0.97 (gap >= 0.15), response >= 0.6x the model",
        "Marker camera on, plate at home: step each address +3, -3 deg (others held, <= 1 A); average the markers on each hold.",
        "none: the camera checks above decide",
    ),
    Step(
        "homing",
        "Homing: turn counts (A blocks + C camera)",
        "§1.1",
        "A and C agree on all six turn counts, margin < 0.25 turn (warn from 0.16), the boot cranks near H5's landing, all markers in view",
        "Boot from the blocks, camera on: record the six cranks the boot resolved and the marker pixels.",
        "Hardware D (limit switches) / E (absolute sensor) only if C is unusable (H4)",
    ),
    Step(
        "level",
        "Level / tilt / homing residual, coarse",
        "§2",
        "7 holds, all held; residual tilt <= 0.1 deg, pose <= 1.0 mm / 0.25 deg (1 sigma over the test poses), crank sd <= 0.25 deg",
        "7 Balance holds (calibrate.BASES), hub on --ball golf: a golf ball by hand at the centre, let go, Balance 3.2 s; `level --plan` lists the bases.",
        "Real rolling dead band (level.FLOOR 0.03 deg) is assumed [open #4]; workspace size [open #7]",
    ),
    Step(
        "servo",
        "Servo response: kp, kv, td, ceilings, J0 (+ tap)",
        "§3, §6",
        "dry runs at scale 0.25 and 0.4 first (peak <= 1500 RPM, no 0x9D/0x3E); kp, kv, J0 within 0.5-2x the fitted drive; td <= 4 ms (warn to 6); tap misfit <= 0.2",
        "Level plate, hand on the supply, 0x9D = 129 deg: `servo --scale 0.25`, `--scale 0.4`, then the full 19 s stream and the hammer tap (soft mallet).",
        "Back-drive friction, belt compliance, supply sag are in the log but not extracted [open #6]",
    ),
    Step(
        "latency",
        "Camera latency (H7 gate)",
        "§4, §9 H7",
        "tau <= 30 ms (STOP otherwise, do not tune around it); 3 repeats, sd <= 0.5 ms (warn to 3, then the early end); residual <= 1 px",
        "Plate level, markers on: the 5 s multisine shake, 3 times.",
        "If tau > 30 ms the camera / mode is the user's call (H7)",
    ),
    Step(
        "camera",
        "Camera noise, intrinsics and extrinsics",
        "§4, §4.1",
        "residual <= 0.3 px (warn to 0.6); two pose subsets agree <= 0.3 mm; noise <= 1 px (warn to 2); eye < 10 mm, turn < 3 deg, |f| < 3 %",
        "Marker pattern lit: the plate at the 24 poses of calibrate.CAM_POSES (1.5 s each); a still plate >= 50 frames.",
        "Pattern layout [open #3], 102 deg diagonal vs horizontal [open #2], lens distortion / acrylic [open #9], rim-camera jig [open #8]",
    ),
    Step(
        "level-final",
        "Level / tilt / homing residual, final",
        "§2",
        "14 holds, all held; residual tilt <= 0.1 deg, pose <= 0.5 mm / 0.12 deg, crank sd <= 0.25 deg",
        "The same holds with the 14 bases of calibrate.PLAN, the host trimmed by the coarse Cal (its trim is recorded in each hold).",
        "Catch's pingpong half-tolerance 0.125 deg per crank needs the real dead band <= 0.03 deg",
    ),
    Step(
        "validate",
        "Sim-vs-real validation suite",
        "§6",
        "every metric of 5 scripts, 3 Balance cases and the hold-out tap inside suite.TOL (a tolerance below 3 sigma of the repeats is not a test)",
        "Record the 5 scripts, 3 Balance cases and tap2 (3 repeats each) into runs/; the earlier steps' files are the rest of the dossier.",
        "A miss names the step to redo; do not train RL on a sim that failed it",
    ),
)
BY_ID = {s.id: s for s in STEPS}
STEP_IDS = tuple(s.id for s in STEPS)  # the order: the runbook, `status`, `all` and the calibration file's steps all follow it
DEPENDS = {
    "can": (),
    "h5": ("can",),
    "legmap": ("can",),
    "homing": ("can", "h5"),
    "level": ("homing",),
    "servo": ("level",),
    "latency": ("level",),
    "camera": ("level", "latency"),
    "level-final": ("servo", "latency", "camera"),
    "validate": ("level-final", "servo", "latency"),
}  # step -> the steps it was fitted on (a redo makes it stale)
PRODUCES = {"legmap": ("legmap", "sign"), "homing": ("turns",), "level": ("zero",), "level-final": ("zero",)}  # step -> the host keys it derives
H5_PASS = 1.0  # deg of spread a repeatable landing stays within (the H5 gate, ident/step_can.py; the wiring check's landing tolerance: host/calrun/wiring.py)
H5_REPEATS = 10  # the H5 back-drive test's repeats: its gate (ident/step_can.py) and its recorder (host/calrun/calrecord.py) both count them


def next_info(f) -> dict | None:
    """The first bring-up step not done, as {step, title, human, gate}; None when every step is done. `f` is the bring-up's CalFile
    (host/cal/calfile.py: next_step()). `python -m ident.bringup next` and `cal.next` both give this answer."""
    n = f.next_step()
    if n is None:
        return None
    s = BY_ID[n]
    return {"step": n, "title": s.title, "human": s.human, "gate": s.gate}


def step_list(f) -> list[dict]:
    """The whole bring-up in its order: {step, title, human, gate, status} per step, status the CalFile's (todo | done | failed | stale).
    The page's runbook and `python -m ident.bringup status` read this one list; next_info is the first step whose status is not done."""
    return [{"step": s.id, "title": s.title, "human": s.human, "gate": s.gate, "status": f.status(s.id)} for s in STEPS]
