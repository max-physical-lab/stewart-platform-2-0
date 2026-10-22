"""The RL action's region: a box of poses about home that the shield clamps every action into.

The default region is the certified box (space/boxrun.py's output, versioned as design/box_A.json: docs/workflow.md;
REGION "certified"). The interim
box, before it, was checked here by the fast
wall's own walks (space/project.py project) from home to each of its 64 corners and 12 face centers and to
random interior points. A walk that reaches its target certifies the segment (the error balls' cover), so the
box's skeleton is certified; the interior between the segments is not proven. Corners do not suffice: a
15/15/8/10/10/6 box passed all 64 and failed 3 of 1024 interior walks (leg–leg rod yokes where tilt and
translation combine: the space is not convex), so the interim box is the largest of those tried with every one of 2124
walks through: 12/12/8/8/8/6 (21 s). Deployment adds project() per
tick (host/wallgate.py), so the real machine never leaves the certified space whatever the box says.

The one interface: every consumer (env, oracle authority, baselines, actor) reads the region as box() (half-widths
about the base, pose order) or `unit` (an offset in boxes), and SP2_REGION (kind()) names which: "interim" (the box above) or
"certified" (space/box.py certify_box's box, design/box_A.json: symmetric half-widths min(−lo, hi) per axis, an
axis it did not certify held at home, 0; yaw is not certified, so the yaw action does nothing). Swapping is SP2_REGION; an actor carries the box it was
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
import functools
import hashlib
import itertools
import json
import os
import time
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parent.parent
INTERIM = np.array([12.0, 12.0, 8.0, 8.0, 8.0, 6.0])  # ± about home
# the certified box: space/boxrun.py's output, versioned (docs/workflow.md: how to reproduce it); SP2_BOX picks another
# (a candidate shape: the law's stamp hashes the file's bytes, so a law, bank or actor of one box is refused under another)
BOX_FILE = ROOT / "design" / "box_A.json"
EXCITE = np.array([12.0, 12.0, 8.0, 15.0, 15.0, 6.0])  # ± about home: the drive fit's excitation's cap (the union of
# the 2026-10-22 candidate boxes); the excitation itself is excite() (rl/excite.py)
DELTA_BOX = 0.25  # boxes off the encoders' pose at full action (rl/env.py's "delta" family; rl/policy.py deploys it)
OVER = 2.0  # the excitation reaches this × the region: the delta family overshoots 1.05–1.26× (rl/overshoot.py), the pose
# family's full-box jumps 1.5–3.3× (2× covers most axes of it)
POSE = ("x", "y", "z", "roll", "pitch", "yaw")
OUT = ROOT / "design" / "out" / "rl" / "region.json"


def certified_path() -> Path:
    return Path(os.environ.get("SP2_BOX") or BOX_FILE)


def certified(path: Path | None = None) -> np.ndarray:
    """Symmetric half-widths (mm, deg) inside certify_box's [lo, hi] about home; an axis it does not hold: 0.
    Refused (space/boxrun.py load) when box.json is of another motion space than the assets'."""
    from space.boxrun import load

    path = path or certified_path()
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
    """The drive fit's excitation half-widths, in the region's coordinates (rl/excite.py maps them to poses: a pivot
    frame's tilts turn about its pivot, as the policies' do): where the plate goes under this region (OVER × CERT,
    capped by EXCITE).
    Not the union of every candidate: the reduced model's corrections depend on how far it is driven (the linearized
    crank frame; a union fit to 15° gave td 0.7 ms, kp 0.60, ceiling 1.11 against 2.9 ms, 1.25, 2.8 on a 2.75° box)."""
    c = cert()
    ex = np.minimum(EXCITE, OVER * c)
    if (ex < c).any():  # EXCITE caps it below the region: the fit would not see where the plate goes
        raise RuntimeError(f"the excitation {ex.tolist()} does not span the region {c.tolist()}: raise EXCITE")
    return ex


def kind() -> str:
    """The shield's region: SP2_REGION "interim" | "certified" (default), read when used."""
    return os.environ.get("SP2_REGION", "certified")


def region(k: str | None = None) -> np.ndarray:
    k = k or kind()
    return {"interim": lambda: INTERIM.copy(), "certified": certified}[k]()


# The region is read where it is used, not at import (`import rl.*` needs no box.json), and cached per what selects it
# (SP2_REGION, SP2_BOX, SP2_SHRINK as they are at the call): a later change of them is honoured.
def cert() -> np.ndarray:
    """The region's half-widths (mm, deg about the base)."""
    return _cert(kind(), str(certified_path()))


@functools.cache
def _cert(k: str, path: str) -> np.ndarray:
    out = INTERIM.copy() if k == "interim" else certified(Path(path))
    out.flags.writeable = False
    return out


# per axis: the shield's box inside CERT so the plate, overshooting a jump, stays in CERT (rl/overshoot.py); SP2_SHRINK
# ("a,b,c,d,e,f") sets it for a candidate region's study
# box A's (space.boxrun limits 8, 8, 5 mm / 15, 15°; the 2026-10-22 box study: 80 % causally feasible, median mc
# 92.5 mm against the default limits' 54 %, 49.7 mm) under the delta family's worst stream (rl.overshoot --family delta),
# iterated to its fixed point on the η law (2026-10-23: over_cert 0.997–1.005 at the previous iterate; the drive with η is
# 1.5 % stronger in Wdot/A, the plate overshoots CERT by up to 12 % at the 10-22 values)
SHRINK_A = np.array([0.8543, 0.8682, 0.8126, 0.9063, 0.9031, 1.0])
SHRINK_A_OF = "5722045388e4c341"  # sha256[:16] of the box.json it was measured in: another box needs its own (SP2_SHRINK)


def shrink() -> np.ndarray:
    return _shrink(kind(), str(certified_path()), os.environ.get("SP2_SHRINK", ""))


def shrink_path(path: Path | None = None) -> Path:
    """The box file's SHRINK sidecar (<stem>.shrink.json: {"shrink": [6], "of": the box's sha256[:16], ...}): the
    measured SHRINK as data (rl.overshoot's fixed point), not code: writing it leaves the fit's fingerprint, so the law,
    alone. Box A's is the SHRINK_A constant (measured before the sidecar existed)."""
    path = path or certified_path()
    return path.with_name(f"{path.stem}.shrink.json")


@functools.cache
def _shrink(k: str, path: str, env: str) -> np.ndarray:
    side = shrink_path(Path(path))
    if env:
        out = np.array([float(v) for v in env.split(",")])
    elif k != "certified":
        raise RuntimeError("SHRINK_A is box A's: the interim region needs its own (SP2_SHRINK)")
    elif side.exists():
        d = json.loads(side.read_text())
        if d["of"] != hashlib.sha256(Path(path).read_bytes()).hexdigest()[:16]:
            raise RuntimeError(f"{side.name} was measured in another {Path(path).name}: re-measure (rl.overshoot --family delta)")
        out = np.array(d["shrink"], float)
    elif hashlib.sha256(Path(path).read_bytes()).hexdigest()[:16] != SHRINK_A_OF:
        raise RuntimeError(f"SHRINK_A was measured in another {Path(path).name}: re-measure (rl.overshoot --family delta) "
                           "or set SP2_SHRINK")
    else:
        out = SHRINK_A.copy()
    out.flags.writeable = False
    return out


def box() -> np.ndarray:
    """The shield's box: every setpoint inside it (cert() × shrink())."""
    return _box(kind(), str(certified_path()), os.environ.get("SP2_SHRINK", ""))


@functools.cache
def _box(k: str, path: str, env: str) -> np.ndarray:
    out = _cert(k, path) * _shrink(k, path, env)
    out.flags.writeable = False
    return out


def source(k: str | None = None) -> bytes:
    """What the region is made of, for the law's stamp (rl/law.py): box.json's bytes, or the interim box."""
    return certified_path().read_bytes() if (k or kind()) == "certified" else INTERIM.tobytes()


def frame() -> np.ndarray:
    """(3,) mm: the region's pivot c. Its coordinates u = [x′, y′, z, roll, pitch, yaw] (offsets about home) map to the
    pose as pose = home + to_pose(u) = home + u + [(I − R(roll, pitch, yaw))·c, 0, 0, 0]: a pure-tilt u turns the plate
    about c (box.json "frame": "pivot" with "pivot": c, space/box.py's pivot-frame box), so the half-widths bound the
    translation the ball's contact feels (the oracle's p, rl/oracle.py: its authority reads box() as is). The pose
    frame (box A, the interim box): c = 0, to_pose the identity, every caller bit for bit as before."""
    return _frame(kind(), str(certified_path()))


@functools.cache
def _frame(k: str, path: str) -> np.ndarray:
    out = np.zeros(3)
    if k == "certified":
        d = json.loads(Path(path).read_text())
        f = d.get("frame", "pose")
        if f == "pivot":
            c = np.asarray(d.get("pivot", ()), float)
            if c.shape != (3,) or not np.isfinite(c).all():
                raise RuntimeError(f"{Path(path).name}: a pivot-frame box needs \"pivot\": [x, y, z] mm, has {d.get('pivot')!r}")
            out = c
        elif f != "pose":
            raise RuntimeError(f"{Path(path).name}: frame {f!r} (pose | pivot)")
    out.flags.writeable = False
    return out


def box_of(law: dict) -> np.ndarray:
    """box(), refused when the region's pivot is not the law's ball's (rl/pivot.py of_law, within 1e-9 mm): a box of
    another ball's pivot would turn the plate about the wrong point (its tilts no longer pure rotations about the ball)."""
    c = frame()
    if c.any():
        from .pivot import of_law

        want = of_law(law)
        if np.abs(c - want).max() > 1e-9:
            raise RuntimeError(f"{certified_path().name} is in the pivot frame about {c.tolist()}, the law's ball pivots "
                               f"about {want.tolist()}: certify the box for this ball (space.boxrun --pivot {law['ball']})")
    return box()


def shift(rpy: np.ndarray, c: np.ndarray) -> np.ndarray:
    """(..., 3) mm: (I − R)·c for (..., 3) deg, R = Rz(yaw)·Ry(pitch)·Rx(roll) (balance/kin.py pose_rotation)."""
    r, p, y = np.moveaxis(np.radians(rpy), -1, 0)
    cr, sr, cp, sp, cy, sy = np.cos(r), np.sin(r), np.cos(p), np.sin(p), np.cos(y), np.sin(y)
    rows = ((cy * cp, cy * sp * sr - sy * cr, cy * sp * cr + sy * sr), (sy * cp, sy * sp * sr + cy * cr, sy * sp * cr - cy * sr),
            (-sp, cp * sr, cp * cr))
    return np.stack([c[i] - (R0 * c[0] + R1 * c[1] + R2 * c[2]) for i, (R0, R1, R2) in enumerate(rows)], -1)


def to_pose(u: np.ndarray) -> np.ndarray:
    """(..., 6) pose offsets of the region's coordinates u (mm, deg off home)."""
    u, c = np.asarray(u, float), frame()
    if not c.any():
        return u
    out = u.copy()
    out[..., :3] += shift(u[..., 3:], c)
    return out


def from_pose(x: np.ndarray) -> np.ndarray:
    """(..., 6) the region's coordinates of pose offsets x (to_pose's inverse: the rotation is the same in both)."""
    x, c = np.asarray(x, float), frame()
    if not c.any():
        return x
    out = x.copy()
    out[..., :3] -= shift(x[..., 3:], c)
    return out


def unit(x: np.ndarray) -> np.ndarray:
    """A pose offset from the base in boxes, in the region's coordinates (an axis the region holds at home: 0)."""
    b = box()
    return from_pose(x) / np.where(b > 0, b, np.inf)


def setpoint(a: np.ndarray) -> np.ndarray:
    """The pose offset (mm, deg) of a setpoint a in boxes (unit's inverse inside the box)."""
    return to_pose(np.asarray(a, float) * box())


def over(x: np.ndarray) -> np.ndarray:
    """(..., 6) how far pose offsets x are outside the certified region, in boxes per axis (0 inside)."""
    b = box()
    return np.maximum(np.abs(from_pose(x)) - cert(), 0.0) / np.where(b > 0, b, np.inf)


def targets(half: np.ndarray, n_random: int, rng: np.random.Generator) -> np.ndarray:
    corners = np.array(list(itertools.product((-1.0, 1.0), repeat=6))) * half
    faces = np.concatenate([np.diag(half), -np.diag(half)])
    return np.concatenate([corners, faces, rng.uniform(-1, 1, (n_random, 6)) * half])


def check(half: np.ndarray | None = None, n_random: int = 64, seed: int = 0) -> dict:
    half = box() if half is None else half
    from space.project import project_many
    from space.space import FAST
    from twin.space import server

    sp = server().space
    home = np.asarray(json.loads((ROOT / "web" / "assets" / "motion_space.json").read_text())["home"]["pose"], float)
    to = home + to_pose(targets(half, n_random, np.random.default_rng(seed)))  # the region's coordinates
    plats = [sp.platform() for _ in to]
    for P in plats:
        if sp.check(P, home, FAST)["stop"] is not None:
            raise RuntimeError("home is not certified")
    t0 = time.perf_counter()
    r = project_many(sp, plats, to)
    short = np.flatnonzero(~r["reached"])
    return {"box": half.tolist(), "home": home.tolist(), "walks": len(to), "reached": int(r["reached"].sum()),
            "short": [{"target": (to[i] - home).tolist(), "u": float(r["u"][i]), "stop": str(r["stop"][i])} for i in short],
            "wall_s": round(time.perf_counter() - t0, 2)}


def main(argv=None) -> None:
    ap = argparse.ArgumentParser(description=(__doc__ or "").splitlines()[0])
    ap.add_argument("--random", type=int, default=2048)
    ap.add_argument("--box", type=lambda v: np.array([float(x) for x in v.split(",")]), default=None, help="half-widths (default: box())")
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
