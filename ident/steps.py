"""The bring-up's steps in the order of docs/bringup.md: what each is, its gate, what the human does, what is open.

The text here is the single source of the runbook table (`python -m ident.bringup runbook`, pasted into docs/bringup.md) and of
`next`. The functions are resolved by name on first use, so `status` / `next` never load the sim stack.
"""

from __future__ import annotations

import importlib
from dataclasses import dataclass
from functools import partial


@dataclass(frozen=True)
class Step:
    id: str
    title: str
    doc: str  # docs/bringup.md section
    module: str
    gate: str  # the acceptance, in a line
    human: str  # what the human does (the recording; on --real it is theirs)
    open: str  # the user's call / [open] item, or ""


STEPS = (
    Step("can", "Wiring and CAN check", "§1", "step_can",
         "state off/on, no fault, no tripped drive, 6 reads, encoders repeat <= 0.05 deg, 6 distinct addresses, TEC = REC = 0",
         "Supply on, plate on its blocks; poll the Machine for 0.5 s (`step_can.poll_can`) with TEC/REC and the drive addresses.",
         "CAN address <-> leg is wiring (step 3 reports, you sign off)"),
    Step("h5", "H5: power-off back-drive test", "§1.1, §9 H5", "step_can",
         ">= 10 repeats, the plate fell (>= 2 deg of crank), landing spread <= 1 deg (warn to 5.6, the half window)",
         "Hand on the supply: home, record 0x35, release the drives, wait, record again; 10 times; if it did not fall, hold it an hour (creep).",
         "Homing A vs B / D / E and the blocks' design (H4) are the user's"),
    Step("legmap", "Leg mapping and direction", "§1", "step_homing",
         "+3 and -3 deg name the same leg and sign for every address, 6 distinct legs, cos >= 0.97 (gap >= 0.15), response >= 0.6x the model",
         "Marker camera on, plate at home: step each address +3, -3 deg (others held, <= 1 A); average the markers on each hold.",
         "USER signs the table off against the wiring: `legmap --confirm`"),
    Step("homing", "Homing: turn counts (A blocks + C camera)", "§1.1", "step_homing",
         "A and C agree on all six turn counts, margin < 0.25 turn (warn from 0.16), the boot cranks near H5's landing, all markers in view",
         "Boot from the blocks, camera on: record the six cranks the boot resolved and the marker pixels.",
         "Hardware D (limit switches) / E (absolute sensor) only if C is unusable (H4)"),
    Step("level", "Level / tilt / homing residual, coarse", "§2", "step_level",
         "7 holds, all held; residual tilt <= 0.1 deg, pose <= 1.0 mm / 0.25 deg (1 sigma over the test poses), crank sd <= 0.25 deg",
         "7 Balance holds (calibrate.BASES): ball by hand at the centre, let go, Balance 3.2 s; `level --plan` lists the bases.",
         "Real rolling dead band (level.FLOOR 0.03 deg) is assumed [open #4]; workspace size [open #7]"),
    Step("servo", "Servo response: kp, kv, td, ceilings, J0 (+ tap)", "§3, §6", "step_drive",
         "dry runs at scale 0.25 and 0.4 first (peak <= 1500 RPM, no 0x9D/0x3E); kp, kv, J0 within 0.5-2x the fitted drive; td <= 4 ms (warn to 6); tap misfit <= 0.2",
         "Level plate, hand on the supply, 0x9D = 129 deg: `servo --scale 0.25`, `--scale 0.4`, then the full 19 s stream and the hammer tap (soft mallet).",
         "Back-drive friction, belt compliance, supply sag are in the log but not extracted [open #6]"),
    Step("latency", "Camera latency (H7 gate)", "§4, §9 H7", "step_drive",
         "tau <= 30 ms (STOP otherwise, do not tune around it); 3 repeats, sd <= 0.5 ms (warn to 3, then the early end); residual <= 1 px",
         "Plate level, markers on: the 5 s multisine shake, 3 times.",
         "If tau > 30 ms the camera / mode is the user's call (H7)"),
    Step("camera", "Camera noise, intrinsics and extrinsics", "§4, §4.1", "step_camera",
         "residual <= 0.3 px (warn to 0.6); two pose subsets agree <= 0.3 mm; noise <= 1 px (warn to 2); eye < 10 mm, turn < 3 deg, |f| < 3 %",
         "Marker pattern lit: the plate at the 24 poses of calibrate.CAM_POSES (1.5 s each); a still plate >= 50 frames.",
         "Pattern layout [open #3], 102 deg diagonal vs horizontal [open #2], lens distortion / acrylic [open #9], rim-camera jig [open #8]"),
    Step("level-final", "Level / tilt / homing residual, final", "§2", "step_level",
         "14 holds, all held; residual tilt <= 0.1 deg, pose <= 0.5 mm / 0.12 deg, crank sd <= 0.25 deg",
         "The same holds with the 14 bases of calibrate.PLAN, the host trimmed by the coarse Cal (its trim is recorded in each hold).",
         "Catch's pingpong half-tolerance 0.125 deg per crank needs the real dead band <= 0.03 deg"),
    Step("ball", "Ball e and mu (golf, pingpong)", "§5", "step_ball",
         ">= 72 throws, >= 3 per cell, outgoing-velocity residual <= 0.03 m/s (above 0.02: take 168 throws), e in 0.3-1, lambda 0-1.2",
         "Level held plate, a net: drops and the pitcher's oblique throws, no spin, one ball type at a time; arcs from the camera.",
         "mu and e_x need the angled drops of §5.1 (not built): they stay the prior"),
    Step("rally", "Tennis ball and wall (rally)", "§5.2", "step_ball",
         "tennis law as above; wall tape given; >= 20 bounces read, e_w in 0.5-0.95 (sd <= 0.06), tape within 15 mm of the host's own distance",
         "Tape the wall (+-5 mm) and its azimuth, tennis drops, then a rally of >= 20 bounces: `rally --wall-distance M --wall-azimuth DEG`.",
         "Wall mu_w, tennis contact time and C_d stay literature values"),
    Step("validate", "Sim-vs-real validation suite", "§6", "step_validate",
         "every metric of 5 scripts, 3 Balance cases and the hold-out tap inside suite.TOL (a tolerance below 3 sigma of the repeats is not a test)",
         "Record the 5 scripts, 3 Balance cases and tap2 (3 repeats each) into runs/; the earlier steps' files are the rest of the dossier.",
         "A miss names the step to redo; do not train RL on a sim that failed it"),
)
BY_ID = {s.id: s for s in STEPS}


def hooks(step: str):
    """(record, analyse): `record(ctx)` makes the --sim recording, `analyse(ctx) -> Outcome` reads runs/ either way."""
    mod = importlib.import_module(f"ident.{BY_ID[step].module}")
    if step in ("level", "level-final"):
        return partial(mod.record_level, step=step), partial(mod.analyse_level, step=step)
    return getattr(mod, f"record_{step}"), getattr(mod, f"analyse_{step}")


def runbook_md() -> str:
    rows = ["| # | Step (CLI) | Gate | Human does | [open] / user's call |", "|---|---|---|---|---|"]
    for i, s in enumerate(STEPS, 1):
        rows.append(f"| {i} | `{s.id}` {s.title} ({s.doc}) | {s.gate} | {s.human} | {s.open or '—'} |")
    return "\n".join(rows)


def next_info(f) -> dict | None:
    """cal.next (06 P3.5a; `python -m ident.bringup next`): the first bring-up step not done, as {step, title, human, gate}; None when
    every step is done. `f` is the bring-up's CalFile (ident/calfile.py: next_step()). Lives here, not in bringup.py: bringup imports the
    sim stack (ctx, the step modules), and the host's real process reads this (host/calverbs.py) without it."""
    n = f.next_step()
    if n is None:
        return None
    s = BY_ID[n]
    return {"step": n, "title": s.title, "human": s.human, "gate": s.gate}


def step_list(f) -> list[dict]:
    """The whole bring-up in its order: {step, title, human, gate, status} per step, status the CalFile's (todo | done | failed | stale).
    The page's runbook and `python -m ident.bringup status` read this one list; next_info is the first step whose status is not done."""
    return [{"step": s.id, "title": s.title, "human": s.human, "gate": s.gate, "status": f.status(s.id)} for s in STEPS]
