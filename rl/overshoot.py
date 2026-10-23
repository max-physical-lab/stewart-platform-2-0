"""How far the plate goes past the shield's box: the drive's overshoot, measured on the env's own drive model.

The shield bounds the setpoint (rl/region.py box()); the plate follows it through the SERVO42D cascade
(rl/drivekern.py) and overshoots a jump (full-box jumps on the interim 12 mm box carried the plate to 17–20 mm).
So the shield's box is the certified region shrunk per axis (region.SHRINK) until the plate itself stays inside
the region (region.CERT) under the setpoint streams: held targets (--hold, default 0.3–1 s: a jump lands
before the next), each a box corner, one axis at ±1 or a swing from one corner to the opposite, every drive DR draw at full width (rl/dr.py; the level error
left out: a calibration offset, not the drive's motion). Reported per axis: the plate's largest |offset| over
CERT (≤ 1: inside), and the SHRINK that would put it at 1 (a jump's overshoot grows about with its size:
1.12–1.25× of a quarter-box corner jump, 1.2–1.5× of a full one, 1.4–2.0× of a corner-to-corner swing, nominal).
Faster alternation pumps it (holds of 0.03–0.5 s: up to 3.5×): the env charges the plate outside CERT (rl/env.py),
and deployment's per-tick project() bounds the commanded pose, not this overshoot.
`--family delta` (rl/env.py's "delta": the setpoint is the encoders' pose + a·DELTA_BOX boxes): no jump can be
larger than DELTA_BOX off where the plate was read (the last step's pose), so the worst stream is a policy
driving full-on toward the targets above, a = clip((target − read)/DELTA_BOX, ±1), every step.

    uv run python -m rl.overshoot [--envs 256] [--seconds 10] [--family delta]     # -> design/out/rl/overshoot.json
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
from pathlib import Path

import numpy as np

from . import law as L
from .cascade import constants
from .dr import DRSpec, episode
from .drivekern import RING, drive, frame, no_reads
from .model import POSE_OF_JOINT, SI, SUBSTEPS
from .region import DELTA_BOX, box, cert, certified_path, extent, from_pose, setpoint, shrink, shrink_path, unit

POLICY_HZ = 100
OUT = L.LAW.parent / "overshoot.json"


def targets(rng: np.random.Generator, n: int, prev: np.ndarray) -> np.ndarray:
    """(n, 6) in boxes: a corner, one axis at ±1, or the corner opposite the last target."""
    kind = rng.integers(3, size=n)
    corner = rng.choice([-1.0, 1.0], (n, 6))
    one = np.zeros((n, 6))
    one[np.arange(n), rng.integers(6, size=n)] = rng.choice([-1.0, 1.0], n)
    opp = -np.sign(prev + (prev == 0) * corner)
    return np.where(kind[:, None] == 0, corner, np.where(kind[:, None] == 1, one, opp))


def hold_setpoint(ring: np.ndarray, tick0: np.ndarray, per: int, sp: np.ndarray) -> None:
    """Each env's setpoint sp (B, 6) into its own ring row for its next `per` ticks."""
    rows = np.arange(len(sp))
    for j in range(per):
        ring[rows, (tick0 + j) % RING] = sp


def measure(law: dict, envs: int = 256, seconds: float = 10.0, seed: int = 0, hold=(0.3, 1.0), family: str = "pose") -> dict:
    rng = np.random.default_rng(seed)
    B, C = box(), cert()
    c, (jq, jx) = constants(law), frame(law)
    ep = episode(DRSpec(), rng, envs, 1)
    base = np.asarray(law["base"], float)
    per, tick = int(law["rate"] // POLICY_HZ), 1.0 / law["rate"]
    ring, q, qd = np.tile(base, (envs, RING, 1)), np.zeros((envs, 6)), np.zeros((envs, 6))
    delay = np.maximum(0.0, c["td"] + ep.ddelay)
    out, load = np.zeros((envs, per * SUBSTEPS, 12)), np.zeros(envs)
    tgt, until, worst = np.zeros((envs, 6)), np.zeros(envs), np.zeros((envs, 6))
    tick0 = np.zeros(envs, np.int64)
    m_pose = np.asarray(law["inertia"], float)
    for step in range(int(seconds * POLICY_HZ)):
        t = step / POLICY_HZ
        new = until <= t
        if new.any():
            tgt[new] = targets(rng, int(new.sum()), tgt[new])
            until[new] = t + np.exp(rng.uniform(np.log(hold[0]), np.log(hold[1]), int(new.sum())))
        if family == "delta":
            read = unit((q @ jx.T) / SI)  # the last step's plate, in boxes
            sp = np.clip(read + np.clip((tgt - read) / DELTA_BOX, -1, 1) * DELTA_BOX, -1, 1)
        else:
            sp = tgt
        hold_setpoint(ring, tick0, per, base + setpoint(sp))
        drive(ring, tick0, per, SUBSTEPS, tick, base, np.zeros((envs, 2)), jq, jx, q, qd, delay, c["kp"] * ep.drive[:, 0],
              c["kv"] * ep.drive[:, 1], c["vcap"], c["amax"], c["dw"], c["acc_t"], c["brk_t"], c["minv"], ep.drive[:, 2].copy(),
              ep.drive[:, 3].copy(), c["g"], c["n_gear"], c["j0"], POSE_OF_JOINT, SI, m_pose, out, load, *no_reads(envs))
        tick0 += per
        plate = np.empty((envs, per * SUBSTEPS, 6))  # every substep's (the plate's trackers' targets), pose order (mm, deg)
        plate[..., POSE_OF_JOINT] = out[..., :6] / SI[POSE_OF_JOINT]
        worst = np.maximum(worst, extent(from_pose(plate - base)).max(1))  # in the region's coordinates (a disk: its radius)
    ratio = worst.max(0) / np.where(C > 0, C, np.inf)
    over = worst.max(0) / np.where(B > 0, B, np.inf)
    return {"cert": C.tolist(), "shrink": shrink().tolist(), "box": B.tolist(), "plate_max": worst.max(0).round(3).tolist(),
            "over_cert": ratio.round(4).tolist(), "over_box": over.round(4).tolist(),
            "shrink_to_fit": np.where(over > 0, 1.0 / np.maximum(over, 1e-9), 1.0).round(4).tolist(),
            "inside": bool((ratio <= 1.0).all()), "envs": envs, "seconds": seconds, "hold_s": list(hold), "family": family}


def fix(law: dict, envs: int, seconds: float, hold: tuple, family: str, tol: float = 0.01, iters: int = 6) -> dict:
    """SHRINK's fixed point: measure, set each axis's SHRINK × 1/over_cert (the plate's worst over CERT), until every
    over_cert is within tol of 1 (the law is SHRINK's: its excitation is the region's, rl/region.py excite); writes the
    box's sidecar (rl/region.py shrink_path) with the measurement and what it was measured under."""
    cur, rep, n = shrink().copy(), {}, 0
    for n in range(1, iters + 1):
        os.environ["SP2_SHRINK"] = ",".join(f"{v:.6f}" for v in cur)
        rep = measure(law, envs, seconds, hold=hold, family=family)
        over = np.asarray(rep["over_cert"])
        live = cert() > 0
        if np.all(np.abs(over[live] - 1.0) <= tol) or n == iters:  # (cur is what rep measured)
            break
        cur = np.where(live, cur / np.where(over > 0, over, 1.0), cur)
    os.environ.pop("SP2_SHRINK")
    path = certified_path()
    side = {"shrink": [round(float(v), 6) for v in cur], "of": hashlib.sha256(path.read_bytes()).hexdigest()[:16],
            "over_cert": rep["over_cert"], "iterations": n, "converged": bool(np.all(np.abs(np.asarray(rep["over_cert"])[cert() > 0] - 1) <= tol)),
            "family": family, "envs": envs, "seconds": seconds, "hold_s": list(hold), "law": law["inputs"]}
    shrink_path(path).write_text(json.dumps(side, indent=1))
    return {**rep, **side}


def main(argv=None) -> None:
    ap = argparse.ArgumentParser(description=(__doc__ or "").splitlines()[0])
    ap.add_argument("--envs", type=int, default=256)
    ap.add_argument("--seconds", type=float, default=10.0)
    ap.add_argument("--hold", type=float, nargs=2, default=[0.3, 1.0], help="s: each target held this long (log-uniform)")
    ap.add_argument("--family", default="pose", choices=("pose", "delta"))
    ap.add_argument("-o", type=Path, default=OUT)
    ap.add_argument("--fix", action="store_true", help="iterate SHRINK to its fixed point and write the box's sidecar")
    a = ap.parse_args(argv)
    if a.fix:
        rep = fix(L.load(), a.envs, a.seconds, tuple(a.hold), a.family)
        a.o.write_text(json.dumps(rep, indent=1))
        print(json.dumps({k: rep[k] for k in ("shrink", "over_cert", "iterations")}))
        return
    rep = measure(L.load(), a.envs, a.seconds, hold=tuple(a.hold), family=a.family)
    a.o.write_text(json.dumps(rep, indent=1))
    print(json.dumps(rep))


if __name__ == "__main__":
    main()
