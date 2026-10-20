"""Return's strike sheets: the certified (θ, s) region per strike azimuth -> motion_space.json home.strike.

A strike (returning/plan.py) moves the plate on one sheet per azimuth φ: pose(θ, s) = [s·n, z_b + s·n_z
| roll, pitch, 0] with n = n(θ, φ) (the normal leaning θ toward φ, balance/envelope.py `tilt`'s map:
tilted about the pose's origin), z_b home's z; so θ = 0 is the centre line (catching/heave.py's: s =
z − z_b) and at a fixed θ, s is a translation along the plate's normal (the strike's stroke).

Per φ (AZIMUTHS), walked on the fast wall (twin/space.py, the operating error's ball: the wall every
commanded pose keeps to, host/safety.py), each from home:
- the tilt line at s = 0, θ = 0 … REACH in STEP chords: θ_max(φ) where it stops;
- at every θ on THETA_STEP up to θ_max: from (θ, 0) along ±s to FAR: s_lo(θ), s_hi(θ).
The region the planner keeps to (returning/limits.py `inside`): θ ≤ θ_max, s within the bounds of both
grid lines around θ (the narrower) less TRACK_MM, φ the nearer-bounded of its two grid azimuths. Between
lines and azimuths it is sampled, not proven (home's cone and Balance's caps are, the same way).

    sh tools/lane.sh 8 uv run python -m returning.sheet   (a step of `npm run space`, after catching.heave)
"""

from __future__ import annotations

import argparse
import json
import math
import multiprocessing as mp
import os
import tempfile
import time
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path

import numpy as np

from balance.envelope import _all
from space.cores import workers
from space.space import FAST
from twin.space import Space, current_signature

from .limits import SHEET, sheet_pose

ASSET = Path(__file__).resolve().parent.parent / "web" / "assets" / "motion_space.json"
AZIMUTHS = 24  # 15° apart
THETA_STEP = 2.0  # deg between the s lines
STEP = 0.5  # deg per chord of the tilt line
REACH = 45.0  # deg: past every tilt (checked)
FAR = 200.0  # mm along ±s: past both ends


def pose(z_b: float, theta: float, phi: float, s: float) -> np.ndarray:
    return sheet_pose(z_b, theta, phi, s)


def _tilt_to(space: Space, home, z_b, phi, to) -> tuple[float, dict | None]:
    space.reset()
    w = space.segment(home, meshes=FAST)  # pyright: ignore[reportArgumentType] — FAST: the string mode twin/space.py documents (typed bool)
    if w.stop:
        raise RuntimeError(f"home unreachable: {w.stop['text']}")
    if to <= 0:
        return 0.0, None
    ths = np.append(np.arange(STEP, to, STEP), to)
    pw = space.certify_path([pose(z_b, t, phi, 0.0) for t in ths], meshes=FAST)  # pyright: ignore[reportArgumentType] — as above
    if pw.stop is None:
        return to, None
    # the walk's pose: its tilt from vertical (yaw 0)
    r, p = math.radians(pw.pose[3]), math.radians(pw.pose[4])
    return math.degrees(math.acos(min(1.0, math.cos(r) * math.cos(p)))), pw.stop


_space: Space | None = None


def _start(signature: str) -> None:
    global _space
    _space = Space()
    if _space.signature != signature:
        raise SystemExit(f"{ASSET.name} is of another motion space than the assets': run `npm run space`")


def _space_() -> Space:
    assert _space is not None, "the worker's Space (_start)"
    return _space


def _theta_job(job):
    home, z_b, phi = job
    t, stop = _tilt_to(_space_(), home, z_b, phi, REACH)
    if stop is None:
        raise RuntimeError(f"φ {phi}: tilted to REACH {REACH}° without a stop")
    return phi, t, stop["text"]


def _s_job(job):
    home, z_b, phi, theta = job
    out = {}
    for side, s in (("lo", -FAR), ("hi", FAR)):
        t, stop = _tilt_to(_space_(), home, z_b, phi, theta)
        if stop is not None:
            raise RuntimeError(f"φ {phi} θ {theta}: the tilt line stopped at {t:.3f}: {stop['text']}")
        w = _space_().segment(pose(z_b, theta, phi, s), meshes=FAST)  # pyright: ignore[reportArgumentType] — FAST: the string mode twin/space.py documents (typed bool)
        if w.stop is None:
            raise RuntimeError(f"φ {phi} θ {theta}: walked to s {s} without a stop")
        d = w.pose[:3] - pose(z_b, theta, phi, 0.0)[:3]
        out[side] = float(np.sign(s) * np.linalg.norm(d))
        out[side + "_stop"] = w.stop["text"]
    return phi, theta, out


def walk(home, ex) -> dict:
    z_b = float(home[2])
    phis = [360.0 * i / AZIMUTHS for i in range(AZIMUTHS)]
    tmax = {phi: (t, stop) for phi, t, stop in _all(ex, _theta_job, [(list(home), z_b, p) for p in phis])}
    jobs = [(list(home), z_b, p, th) for p in phis for th in np.arange(0.0, tmax[p][0], THETA_STEP)]
    lines = _all(ex, _s_job, jobs)
    out = []
    for p in phis:
        rows = sorted((th, r) for ph, th, r in lines if ph == p)
        out.append({"phi": p, "theta_max": round(tmax[p][0], 3), "stop": tmax[p][1],
                    "theta": [float(th) for th, _ in rows], "s_lo": [round(r["lo"], 3) for _, r in rows],
                    "s_hi": [round(r["hi"], 3) for _, r in rows],
                    "stops": [[r["lo_stop"], r["hi_stop"]] for _, r in rows]})
    return {"wall": FAST, "z_b": z_b, "theta_step": THETA_STEP, "azimuths": out}  # + signature, version (main)


def main() -> None:
    ap = argparse.ArgumentParser(description=(__doc__ or "").splitlines()[0])
    ap.add_argument("--workers", type=int, default=None)
    a = ap.parse_args()
    a.workers = workers() if a.workers is None else a.workers
    data = json.loads(ASSET.read_text())
    signature, home = data["signature"], data["home"]["pose"]
    if current_signature() != signature:
        raise SystemExit(f"{ASSET.name} is of another motion space than the assets': run `npm run space`")
    t0 = time.time()
    with ProcessPoolExecutor(a.workers, mp.get_context("spawn"), initializer=_start, initargs=(signature,)) as ex:
        strike = walk(home, ex)
    data = json.loads(ASSET.read_text())
    if (data["signature"], data["home"]["pose"]) != (signature, home):
        raise SystemExit(f"{ASSET.name} changed while the sheets were walked: run `npm run space`")
    data["home"]["strike"] = {"signature": signature, "version": SHEET, **strike}
    fd, tmp = tempfile.mkstemp(dir=ASSET.parent, suffix=".tmp")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            f.write(json.dumps(data, indent=1, ensure_ascii=False))
        os.chmod(tmp, ASSET.stat().st_mode & 0o777)
        os.replace(tmp, ASSET)
    except BaseException:
        Path(tmp).unlink(missing_ok=True)
        raise
    for az in strike["azimuths"]:
        print(f"φ {az['phi']:5.1f}: θ_max {az['theta_max']:6.2f} ({az['stop']}); s at θ 0 "
              f"[{az['s_lo'][0]:.1f}, {az['s_hi'][0]:.1f}], at θ {az['theta'][-1]:g} [{az['s_lo'][-1]:.1f}, "
              f"{az['s_hi'][-1]:.1f}]")
    print(f"-> {ASSET} home.strike in {time.time() - t0:.0f} s ({a.workers} workers)")


if __name__ == "__main__":
    main()
