"""E5 (docs/mechanics.md; #297): does the gearbox hold the plate with the drives released, and how much torque it holds at least. No person:
at each pose of POSES (from home) the platform is moved there (a certified Go), settles, is released (the drives off: 2.0's gearbox holds it,
user 12-01), its encoders are logged HOLD_S, then the drives are enabled again where it stands and the next pose follows. Every frame's crank
angles go to <dir>/frames.jsonl, one line per pose to <dir>/poses.jsonl (raw: nothing is dropped).

The analysis: per pose and leg, the crank's step at the release (its angle TAKEUP_S after it − the last angle on: the gearbox's lash and
compliance taken up the way gravity loads it), its creep after that (end − at TAKEUP_S), and its gravity torque there (host/rules/dynamics.py
model_for: g(q), N·m). A leg that did not creep held at least |g|: the lower bound of the released drive's holding torque is the largest |g| a
held leg carried (at the crank: hw/params.py HOLD's frame; at the motor ·η/N). 12-05 e5-1205b (REAL): every step is over by 0.3 s.

    SP2_STATE_DIR=~/sp2-state uv run python -m host.analysis.e5rec record NAME [--hub real]    (moves and releases the machine)
    uv run python -m host.analysis.e5rec analyse NAME
"""

from __future__ import annotations

import argparse
import json
import os
import time
from pathlib import Path

import numpy as np

from core.rig import rig_of
from host.analysis import recdrive
from hw.params import drive
from space.scene import home_pose

POSES = [  # mm, deg from home (x y z roll pitch yaw): home, the tilts both ways, low and high, the yaws: each leg loaded both ways
    [0, 0, 0, 0, 0, 0],
    [0, 0, 0, 8, 0, 0],
    [0, 0, 0, -8, 0, 0],
    [0, 0, 0, 0, 8, 0],
    [0, 0, 0, 0, -8, 0],
    [0, 0, -10, 0, 0, 0],
    [0, 0, 10, 0, 0, 0],
    [0, 0, 0, 0, 0, 15],
    [0, 0, 0, 0, 0, -15],
    [0, 0, 0, 0, 0, 0],
]
SETTLE_S, BEFORE_S, HOLD_S, FRAME_DT = (
    1.5,
    0.5,
    8.0,
    0.03,
)  # s: at rest after the Go, logged before the release, logged released; frame pace
TAKEUP_S = (
    1.0  # s after the release: the step is over (12-05 e5-1205b: every leg's by 0.3 s), the creep is measured from here
)
STILL_DEG = (
    0.01  # deg of crank over the hold: under it a leg held (the encoder's step at the crank is 360/2^14/16 = 0.0014°)
)


def out_dir(name: str) -> Path:
    return Path(os.environ.get("SP2_STATE_DIR", str(Path.home() / "sp2-state"))) / "e5" / name


def _log(c, fh, k: int, phase: str, secs: float) -> None:
    """Frames for `secs` (each its own line: host t, crank angles q rad, pose, power state)."""
    end = time.monotonic() + secs
    while time.monotonic() < end:
        h = c.frame(fresh=True, timeout=5.0).get("host", {})
        fh.write(
            json.dumps(
                {
                    "k": k,
                    "phase": phase,
                    "t": h.get("t"),
                    "q": h.get("q"),
                    "pose": h.get("pose"),
                    "power": (h.get("power") or {}).get("state"),
                }
            )
            + "\n"
        )
        time.sleep(FRAME_DT)
    fh.flush()


def record(c, out: Path, log=print) -> str:
    """The poses (client `c` holds the lease, the machine on). -> how it ended: done | stopped: <why>."""

    out.mkdir(parents=True, exist_ok=True)
    home = np.asarray(home_pose(), float)
    with (out / "frames.jsonl").open("a") as fh, (out / "poses.jsonl").open("a") as ph:
        for k, d in enumerate(POSES):
            target = (home + np.asarray(d, float)).tolist()
            try:
                if recdrive.state(c) != "on":
                    c.power("enable", timeout=20)
                recdrive.go(c, target)
                time.sleep(SETTLE_S)
                _log(c, fh, k, "on", BEFORE_S)
                recdrive.release(c)
                t_rel = time.time()
                _log(c, fh, k, "released", HOLD_S)
            except Exception as e:  # noqa: BLE001 a step refused ends the record (what it has is kept)
                return f"stopped at pose {k}: {type(e).__name__}: {e}"
            ph.write(json.dumps({"k": k, "target": target, "from_home": d, "released_at": t_rel}) + "\n")
            ph.flush()
            log(json.dumps({"k": k, "from_home": d}))
        c.power("enable", timeout=20)
        recdrive.go(c, home.tolist())
    return "done"


def _pose(dyn, rows: list[dict], k: int) -> dict | None:
    """One pose's legs: the step at the release and the creep after it (deg), the gravity torque at the release (N·m), held (the creep under
    STILL_DEG) or not. None: no frames either side."""
    on = [r for r in rows if r["phase"] == "on"]
    rel = [r for r in rows if r["phase"] == "released"]
    if not on or not rel:
        return None
    q_on = np.asarray(on[-1]["q"], float)
    after = next((r for r in rel if r["t"] - rel[0]["t"] >= TAKEUP_S), rel[-1])
    step = np.degrees(np.asarray(after["q"], float) - q_on)
    creep = np.degrees(np.asarray(rel[-1]["q"], float) - np.asarray(after["q"], float))
    g = np.asarray(dyn.model(np.asarray(on[-1]["pose"], float))["g"], float)
    return {
        "k": k,
        "pose": on[-1]["pose"],
        "step_deg": step.round(4).tolist(),
        "creep_deg": creep.round(4).tolist(),
        "creep_s": round(float(rel[-1]["t"] - after["t"]), 3),
        "g_nm": g.round(4).tolist(),
        "held": (np.abs(creep) < STILL_DEG).tolist(),
    }


def analyse(out: Path) -> dict:
    """Per pose and leg: the step at the release and the creep after it (deg), the crank's gravity torque (N·m); the holding lower bound."""
    from host.rules.dynamics import model_for  # lazy: mujoco

    rig = rig_of()
    dyn = model_for(rig)
    gear = drive(rig, dyn.j0)
    rows = [json.loads(ln) for ln in (out / "frames.jsonl").read_text().splitlines()]
    per = [
        p
        for k in sorted({r["k"] for r in rows})
        if (p := _pose(dyn, [r for r in rows if r["k"] == k and r["q"] is not None], k)) is not None
    ]
    held_g = [abs(g) for p in per for g, h in zip(p["g_nm"], p["held"], strict=True) if h]
    bound = max(held_g, default=0.0)
    return {
        "poses": per,
        "all_held": all(all(p["held"]) for p in per),
        "step_deg_max": max((abs(x) for p in per for x in p["step_deg"]), default=0.0),
        "hold_crank_nm_at_least": bound,
        "hold_motor_nm_at_least": bound * gear["efficiency"] / gear["ratio"],
        "ratio": gear["ratio"],
        "efficiency": gear["efficiency"],
    }


def main() -> None:
    ap = argparse.ArgumentParser(description=(__doc__ or "").split("\n\n")[0])
    ap.add_argument("step", choices=("record", "analyse"))
    ap.add_argument("name")
    ap.add_argument("--hub", default="real")
    a = ap.parse_args()
    out = out_dir(a.name)
    if a.step == "analyse":
        doc = analyse(out)
        (out / "report.json").write_text(json.dumps(doc, indent=1))
        print(json.dumps({k: v for k, v in doc.items() if k != "poses"}))
        return
    from host.client.api import Client  # lazy: defers aiohttp
    from host.client.cli import hub_url  # lazy: defers aiohttp

    c = Client(hub_url(a.hub), who="e5rec")
    c.claim()
    try:
        print(record(c, out))
    finally:
        c.close()


if __name__ == "__main__":
    main()
