"""The RL action's region: a box of poses about home that the shield clamps every action into.

The default region is the certified box (space/boxrun.py's web/assets/box.json, REGION "certified"). The interim
box, before it: BOX was checked here by the fast
wall's own walks (space/project.py project) from home to each of its 64 corners and 12 face centers and to
random interior points. A walk that reaches its target certifies the segment (the error balls' cover), so the
box's skeleton is certified; the interior between the segments is not proven. Corners do not suffice: a
15/15/8/10/10/6 box passed all 64 and failed 3 of 1024 interior walks (leg–leg rod yokes where tilt and
translation combine: the space is not convex), so BOX is the largest of those tried with every one of 2124
walks through: 12/12/8/8/8/6 (21 s). Deployment adds project() per
tick (host/wallgate.py), so the real machine never leaves the certified space whatever the box says.

The one interface: every consumer (env, oracle authority, baselines, actor) reads the region as BOX (half-widths
about the base, pose order) or `unit` (an offset in boxes), and REGION names which: "interim" (the box above) or
"certified" (space/box.py certify_box's asset web/assets/box.json: symmetric half-widths min(−lo, hi) per axis, an
axis it did not certify held at home, 0; yaw is not certified, so the yaw action does nothing). Swapping is REGION's one line; an actor carries the box it was
trained in and is refused in another (rl/policy.py), and the bank's labels follow it (rl/bank.py authority).

    uv run python -m rl.region [--random 2048]       # writes design/out/rl/region.json

**This file is in the drive fit's import closure** (rl/fit.py → rl/law.py stamps the law with code_fingerprint of
it): any change to what its code does voids every law, bank and actor stamp (a refit, a relabel, a retrain).
Comments and docstrings are free (the fingerprint strips them); a helper that is not the region's (an action
curve, an observation scale) belongs elsewhere (rl/policy.py expo: d0c01b18 put it here and voided the box
study's laws, f4370606 moved it out).

Units: mm, deg; offsets from home (pose order x y z roll pitch yaw).
"""

from __future__ import annotations

import argparse
import hashlib
import itertools
import json
import os
import time
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parent.parent
INTERIM = np.array([12.0, 12.0, 8.0, 8.0, 8.0, 6.0])  # ± about home
# the certified box (space/boxrun.py's output); SP2_BOX picks another (a candidate shape: the law's stamp hashes
# the file's bytes, so a law, bank or actor of one box is refused under another)
CERTIFIED = Path(os.environ.get("SP2_BOX") or ROOT / "web" / "assets" / "box.json")
REGION = os.environ.get("SP2_REGION", "certified")  # the shield's region: "interim" | "certified"
EXCITE = np.array([12.0, 12.0, 8.0, 15.0, 15.0, 6.0])  # ± about home: the drive fit's excitation's cap (the union of
# the 2026-10-22 candidate boxes); the excitation itself is excite() (rl/excite.py)
DELTA_BOX = 0.25  # boxes off the encoders' pose at full action (rl/env.py's "delta" family; rl/policy.py deploys it)
OVER = 2.0  # the excitation reaches this × the region: the delta family overshoots 1.05–1.26× (rl/overshoot.py), the pose
# family's full-box jumps 1.5–3.3× (2× covers most axes of it)
POSE = ("x", "y", "z", "roll", "pitch", "yaw")
OUT = ROOT / "design" / "out" / "rl" / "region.json"


def certified(path: Path = CERTIFIED) -> np.ndarray:
    """Symmetric half-widths (mm, deg) inside certify_box's [lo, hi] about home; an axis it does not hold: 0.
    Refused (space/boxrun.py load) when box.json is of another motion space than the assets'."""
    from space.boxrun import load

    if not path.exists():
        raise RuntimeError(f"no {path.name}: `uv run python -m space.boxrun` certifies it")
    d = load(path)  # its motion space is the assets' (signature)
    if d.get("wall") != "fast" or not d.get("own") or "assumed" not in d:
        raise RuntimeError(f"{path.name}: certified on wall {d.get('wall')!r}, own {d.get('own')!r}: the shield needs the fast "
                           "wall's box with each pose's own error ball (space.boxrun's default)")
    half = np.zeros(6)
    for ax, lo, hi in zip(d["axes"], d["lo"], d["hi"]):
        half[POSE.index(ax)] = min(-lo, hi)
    return half


def excite() -> np.ndarray:
    """The drive fit's excitation half-widths: where the plate goes under this region (OVER × CERT, capped by EXCITE).
    Not the union of every candidate: the reduced model's corrections depend on how far it is driven (the linearized
    crank frame; a union fit to 15° gave td 0.7 ms, kp 0.60, ceiling 1.11 against 2.9 ms, 1.25, 2.8 on a 2.75° box)."""
    ex = np.minimum(EXCITE, OVER * CERT)
    if (ex < CERT).any():  # EXCITE caps it below the region: the fit would not see where the plate goes
        raise RuntimeError(f"the excitation {ex.tolist()} does not span the region {CERT.tolist()}: raise EXCITE")
    return ex


def region(kind: str = REGION) -> np.ndarray:
    return {"interim": lambda: INTERIM.copy(), "certified": certified}[kind]()


CERT = region()  # the region's half-widths (mm, deg about the base)
# per axis: the shield's box inside CERT so the plate, overshooting a jump, stays in CERT (rl/overshoot.py); SP2_SHRINK
# ("a,b,c,d,e,f") sets it for a candidate region's study
# box A's (space.boxrun limits 8, 8, 5 mm / 15, 15°; the 2026-10-22 box study: 80 % causally feasible, median mc
# 92.5 mm against the default limits' 54 %, 49.7 mm) under the delta family's worst stream (rl.overshoot --family delta)
SHRINK_A = np.array([0.8737, 0.8983, 0.9117, 0.9301, 0.9427, 1.0])
SHRINK_A_OF = "5722045388e4c341"  # sha256[:16] of the box.json it was measured in: another box needs its own (SP2_SHRINK)
if os.environ.get("SP2_SHRINK"):
    SHRINK = np.array([float(v) for v in os.environ["SP2_SHRINK"].split(",")])
elif REGION == "certified" and hashlib.sha256(CERTIFIED.read_bytes()).hexdigest()[:16] != SHRINK_A_OF:
    raise RuntimeError(f"SHRINK_A was measured in another {CERTIFIED.name}: re-measure (rl.overshoot --family delta) or set SP2_SHRINK")
else:
    SHRINK = SHRINK_A
BOX = CERT * SHRINK  # the shield's box: every setpoint inside it


def source(kind: str = REGION) -> bytes:
    """What the region is made of, for the law's stamp (rl/law.py): box.json's bytes, or the interim box."""
    return CERTIFIED.read_bytes() if kind == "certified" else INTERIM.tobytes()


def unit(x: np.ndarray) -> np.ndarray:
    """An offset from the base in boxes (an axis the region holds at home: 0)."""
    return np.asarray(x, float) / np.where(BOX > 0, BOX, np.inf)


def targets(box: np.ndarray, n_random: int, rng: np.random.Generator) -> np.ndarray:
    corners = np.array(list(itertools.product((-1.0, 1.0), repeat=6))) * box
    faces = np.concatenate([np.diag(box), -np.diag(box)])
    return np.concatenate([corners, faces, rng.uniform(-1, 1, (n_random, 6)) * box])


def check(box: np.ndarray = BOX, n_random: int = 64, seed: int = 0) -> dict:
    from space.project import project_many
    from space.space import FAST
    from twin.space import server

    sp = server().space
    home = np.asarray(json.loads((ROOT / "web" / "assets" / "motion_space.json").read_text())["home"]["pose"], float)
    to = home + targets(box, n_random, np.random.default_rng(seed))
    plats = [sp.platform() for _ in to]
    for P in plats:
        if sp.check(P, home, FAST)["stop"] is not None:
            raise RuntimeError("home is not certified")
    t0 = time.perf_counter()
    r = project_many(sp, plats, to)
    short = np.flatnonzero(~r["reached"])
    return {"box": box.tolist(), "home": home.tolist(), "walks": len(to), "reached": int(r["reached"].sum()),
            "short": [{"target": (to[i] - home).tolist(), "u": float(r["u"][i]), "stop": str(r["stop"][i])} for i in short],
            "wall_s": round(time.perf_counter() - t0, 2)}


def main(argv=None) -> None:
    ap = argparse.ArgumentParser(description=(__doc__ or "").splitlines()[0])
    ap.add_argument("--random", type=int, default=2048)
    ap.add_argument("--box", type=lambda v: np.array([float(x) for x in v.split(",")]), default=BOX)
    ap.add_argument("-o", type=Path, default=OUT)
    a = ap.parse_args(argv)
    rep = check(a.box, n_random=a.random)
    a.o.parent.mkdir(parents=True, exist_ok=True)
    a.o.write_text(json.dumps(rep, indent=1))
    print(f"{rep['reached']}/{rep['walks']} walks reach their target ({rep['wall_s']} s) -> {a.o}")
    for s in rep["short"][:10]:
        print(f"  short at u {s['u']:.3f} toward {np.round(s['target'], 1)}: {s['stop']}")


if __name__ == "__main__":
    main()
