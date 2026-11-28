"""Skip watch: one still frame of the board says how far each crank has moved against its motor since the baseline.

The motor's encoder sits before the belts (two GT2 stages 20T -> 80T, docs/mechanics.md §1). A belt that jumps a tooth turns the
crank against the motor by a whole tooth: 1.125° of crank on stage 1 (a tooth of the 80T intermediate pulley, through 1:4),
4.5° on stage 2 (the 80T crank pulley); a crank slipping on its shaft by any amount. The encoders cannot see it; the camera can.

**The baseline** (once, from camd's recordings: ident/boardrun.py) fixes everything but the cranks: the camera's pose (6), the
board's placement (4) and each leg's effective rod length (6), with the cranks' zeros held at the legs' calibration. A length,
not a zero, takes up the geometry's error: on felix's two recordings (2026-11-28, 38 stills) zeros alone left 0.78 px, lengths
0.65 px (both together cannot be told apart near pose 0), and it is what a still is then judged against. After that a single
still gives six numbers (the plate's pose) for six unknowns (each crank's error), so one frame checks every leg: on those
recordings one still's error was 0.11–0.16° sd per leg, 0.53° worst. LIMIT 0.6° flags a stage-1 tooth (1.125°) with margin.

Recovery is `lg zero` with the angle the camera sees (legsd's rezero: nothing moves; a leg that is on is braked first).
Only at a still; the board on its pins as at the baseline (off and back on: re-check against a known-good still first).

    uv run python -m ident.skipwatch baseline <rec dir>... --out B.json [--rig R]   each dir: rows.jsonl, intrinsics.json, runs/
    uv run python -m ident.skipwatch check B.json [--frames 8] [--apply]           the legs as they stand now (felix's camd, legsd)
    uv run python -m ident.skiplanding B.json [--apply]                            every landing at pose 0, logged (felix)
"""

from __future__ import annotations

import argparse
import copy
import glob
import json
import subprocess
import time
import urllib.request
from dataclasses import asdict, dataclass
from pathlib import Path

import numpy as np

from balance.camera import Camera
from balance.kin import CrankIK
from balance.plant import ASSETS
from vision.intrinsics import Intrinsics, to_model
from vision.target import Target, nominal, placed

from . import boardcal as BC
from .boardfit import lens, pnp_pose
from .extrinsics import moved
from .marker import pixels

TOOTH = (1.125, 4.5)  # deg of crank: one tooth of belt stage 1, of stage 2
LIMIT = 0.6  # deg: a crank moved against its motor (one still's worst on the baseline recordings: 0.53°)
TRUST_PX = 2.0  # a still whose rms is above this is not judged (the board moved on the plate, glare, a hand in view)
ROD_STEP = 1e-3  # mm
LEGSD, CAMD, FELIX = "http://100.118.39.104:8740", "http://100.118.39.104:8751", "chenliangyu@100.118.39.104"
LG = "~/tmp/sp2/bin/lg"


@dataclass
class Baseline:
    cam: list[float]  # boardfit's camera offset (eye mm, turn deg): `moved`
    board: list[float]  # the board on the plate: x, y mm, yaw deg, scale − 1
    rod_mm: list[float]  # each leg's rod length − the rig's
    intr: dict  # the lens (Intrinsics.to_json) frames are read through
    rms_px: float
    stills: int

    def save(self, path: Path) -> None:
        Path(path).write_text(json.dumps(asdict(self), indent=1))

    @staticmethod
    def load(path: Path) -> Baseline:
        return Baseline(**json.loads(Path(path).read_text()))


def with_rods(ik: CrankIK, d_mm) -> CrankIK:
    """A copy of `ik` whose legs' rods are d_mm longer (the numba kernels read the rods from `_K`)."""
    out = copy.copy(ik)
    out.rod = ik.rod + np.asarray(d_mm, float)
    out._K = np.ascontiguousarray(np.column_stack([out.upper, out.pivot, out.e1, out.e2, out.c, out.rod]))
    out._fk_J, out._fold = None, None
    return out


class Model:
    """The machine as the baseline sees it: a still's (q, corners) -> each crank's error (deg, true − read, host sign)."""

    def __init__(self, rig: dict, bl: Baseline, target: Target | None = None):
        self.target, self.intr, self.cam0 = target or Target(), Intrinsics.from_json(bl.intr), Camera(rig)
        self.cam = moved(lens(self.cam0, self.target, self.intr.through_cover), [*bl.cam, 0.0])
        self.L = placed(nominal(self.target, self.cam0.plate_top, self.cam0.plate_t), np.asarray(bl.board, float))
        self.ik = with_rods(CrankIK(rig), bl.rod_mm)

    def crank_error(self, q: np.ndarray, ids: np.ndarray, px_raw: np.ndarray, iters: int = 8) -> tuple[np.ndarray, float]:
        px = to_model(self.intr, px_raw, self.cam0)
        g, y, e = pnp_pose(self.cam, self.L[ids], px), px.ravel(), np.zeros(6)

        def f(e):
            return pixels(self.ik.forward(q + e, guess=g, chord=False), self.cam, self.L[ids]).ravel()

        for _ in range(iters):
            r0 = f(e)
            J = np.stack([(f(e + 1e-5 * d) - r0) / 1e-5 for d in np.eye(6)], 1)
            st = np.linalg.lstsq(J, y - r0, rcond=None)[0]
            e = e + st
            if np.abs(st).max() < 1e-7:
                break
        return np.degrees(e), float(np.sqrt(np.mean((y - f(e)) ** 2)))


def teeth(e_deg: float) -> int:
    """Whole stage-1 teeth in a crank's error (0: none, or not a whole number of them)."""
    k = round(e_deg / TOOTH[0])
    return k if abs(e_deg) >= LIMIT and abs(e_deg - k * TOOTH[0]) < LIMIT / 2 else 0


def correction(e_deg: float) -> float:
    """What recovery sets right: a skip is whole teeth exactly (the calibration comes back, not the camera's read of it)."""
    k = teeth(e_deg)
    return k * TOOTH[0] if k else (e_deg if abs(e_deg) >= LIMIT else 0.0)


def verdict(e_deg: float) -> str:
    if abs(e_deg) < LIMIT:
        return "ok"
    k = teeth(e_deg)
    if k:
        st2 = f" or {k // 4:+d} stage-2" if k % 4 == 0 else ""
        return f"SKIPPED {k:+d} stage-1 tooth{st2}"
    return "MOVED (not a whole tooth: the crank on its shaft?)"


def fit_baseline(rig: dict, recs: list[tuple[list[BC.Still], Intrinsics]], iters: int = 15) -> Baseline:
    """Pooled fit: camera 6 + board 4 + rods 6, the cranks at their calibration (the recordings' q); started from selfcal."""
    cam0, ik, t = Camera(rig), CrankIK(rig), Target()
    p0 = BC.selfcal(cam0, ik, t, recs[0][0], recs[0][1])[0]
    cam1 = lens(cam0, t, recs[0][1].through_cover)
    base = nominal(t, cam0.plate_top, cam0.plate_t)
    obs = [(s.q, s.ids, to_model(intr, s.px, cam0)) for sts, intr in recs for s in sts]
    c0, L0 = moved(cam1, [*p0[:6], 0.0]), placed(base, p0[6:10])
    guess = [pnp_pose(c0, L0[ids], px) for _, ids, px in obs]
    y = np.concatenate([px.ravel() for _, _, px in obs])
    step = np.r_[BC.STEP[:10], [ROD_STEP] * 6]
    p = np.r_[p0[:10], np.zeros(6)]

    def f(p):
        k, c, L = with_rods(ik, p[10:]), moved(cam1, [*p[:6], 0.0]), placed(base, p[6:10])
        return np.concatenate([pixels(k.forward(q, guess=g, chord=False), c, L[ids]).ravel() for (q, ids, _), g in zip(obs, guess)])

    for _ in range(iters):
        r0 = f(p)
        J = np.stack([(f(p + h * e) - r0) / h for e, h in zip(np.eye(16), step)], 1)
        st = np.linalg.lstsq(J, y - r0, rcond=None)[0]
        p = p + st
        if np.abs(st / step).max() < 1e-2:
            break
    rms = float(np.sqrt(np.mean((y - f(p)) ** 2)))
    return Baseline(p[:6].tolist(), p[6:10].tolist(), p[10:].tolist(), recs[-1][1].to_json(), rms, len(obs))


def recording(d: Path) -> tuple[list[BC.Still], Intrinsics]:
    """A camd recording copied with its lens and legsd's run files: <d>/rows.jsonl, intrinsics.json, runs/*.jsonl."""
    rows = BC.load(d)
    runs = sorted(glob.glob(str(d / "runs" / "*.jsonl")))
    if runs:
        rows = BC.retime(rows, *BC.ticks(runs))
    return [s for s in BC.stills(rows) if s.frames >= 8], Intrinsics.load(d / "intrinsics.json")


def _get(url: str) -> dict:
    with urllib.request.urlopen(url, timeout=5) as r:
        return json.loads(r.read())


def grab(frames: int) -> tuple[BC.Still | None, dict]:
    """`frames` new detections from camd with legsd's theta at each (2 decimals): the one still they make, or None."""
    rows, last = [], None
    t_end = time.monotonic() + 3 + frames
    while len(rows) < frames and time.monotonic() < t_end:
        fr, st = _get(CAMD + "/frame"), _get(LEGSD + "/api/status")
        if fr["wall"] != last and len(fr["ids"]) >= BC.MIN_IDS:
            rows.append({"t": fr["wall"], "theta": st["theta"], "ids": fr["ids"], "px": fr["px"]})
            last = fr["wall"]
        time.sleep(0.1)
    sts = BC.stills(rows) if len(rows) == frames else []
    return (sts[0] if len(sts) == 1 and sts[0].frames == frames else None), _get(LEGSD + "/api/status")


@dataclass
class Judgement:
    state: str
    theta: list[float]  # legsd's, the still's mean
    e_deg: list[float]  # each crank's error (true − read), host degrees
    rms_px: float
    corners: int
    bad: list[int]  # legs past LIMIT (empty when rms_px > TRUST_PX: not judged)
    cmds: list[str]  # the recovery for `bad`

    @property
    def trusted(self) -> bool:
        return self.rms_px <= TRUST_PX


def judge(model: Model, frames: int) -> Judgement | None:
    """One still now (None: the legs or the board moved, or too few corners) and what it says of every crank."""
    still, st = grab(frames)
    if still is None:
        return None
    e, rms = model.crank_error(still.q, still.ids, still.px)
    bad = [i for i in range(6) if verdict(e[i]) != "ok"] if rms <= TRUST_PX else []
    cmds = [c for i, c in enumerate(BC.zero_commands(np.array([correction(x) for x in e]), np.asarray(still.theta))) if i in bad]
    return Judgement(st["state"], np.round(still.theta, 3).tolist(), np.round(e, 3).tolist(), round(rms, 3), len(still.ids), bad, cmds)


def lg(cmd: str) -> str:
    """Run `lg <cmd>` on felix (here when this is felix)."""
    here = Path(LG).expanduser()
    argv = [str(here), *cmd.split()] if here.exists() else ["ssh", FELIX, f"{LG} {cmd}"]
    out = subprocess.run(argv, capture_output=True, text=True, timeout=30)
    return (out.stdout + out.stderr).strip()


def check(model: Model, frames: int, apply: bool) -> int:
    j = judge(model, frames)
    if j is None:
        print(f"no still: the legs or the board moved during {frames} frames, or camd sees < {BC.MIN_IDS} corners")
        return 2
    print(f"legsd {j.state}, theta {np.round(j.theta, 2).tolist()}; {j.corners} corners, rms {j.rms_px:.2f} px")
    if not j.trusted:
        print(f"rms above {TRUST_PX} px: not judged (is the board where the baseline had it?)")
        return 2
    for i, x in enumerate(j.e_deg):
        print(f"  id{i + 1}: {x:+6.2f} deg  {verdict(x)}")
    if not j.bad:
        return 0
    print("recovery (`lg zero`, nothing moves; a leg that is on is braked):\n  " + "\n  ".join(j.cmds))
    if apply:
        for c in j.cmds:
            print(f"  {c}: {lg(c.removeprefix('lg '))}")
    return 1


def main() -> None:
    ap = argparse.ArgumentParser(description=(__doc__ or "").split("\n\n")[0])
    sub = ap.add_subparsers(dest="step", required=True)
    b = sub.add_parser("baseline")
    b.add_argument("recs", type=Path, nargs="+")
    b.add_argument("--out", type=Path, required=True)
    c = sub.add_parser("check")
    c.add_argument("baseline", type=Path)
    c.add_argument("--frames", type=int, default=8)
    c.add_argument("--apply", action="store_true", help="run the `lg zero` recovery on felix")
    for p in (b, c):
        p.add_argument("--rig", type=Path, default=ASSETS / "rig.json")
    a = ap.parse_args()
    rig = json.loads(a.rig.read_text())
    if a.step == "baseline":
        recs = [recording(d) for d in a.recs]
        bl = fit_baseline(rig, recs)
        bl.save(a.out)
        print(f"{a.out}: {bl.stills} stills, rms {bl.rms_px:.3f} px, rods {np.round(bl.rod_mm, 2).tolist()} mm")
        return
    raise SystemExit(check(Model(rig, Baseline.load(a.baseline)), a.frames, a.apply))


if __name__ == "__main__":
    main()
