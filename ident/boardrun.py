"""The board calibration's still poses (`plan`). Driving them (`go`) is disabled until P3.6 (U14): it drove the retired legs daemon
(04 P1.8, 00-R19); P3.6's `calrun.board.record` drives these poses through the hub. The pure functions stay for it.

The poses (`design`): pose 0, each axis to + and − of BOX × scale, six mixed corners at 0.7 of it, pose 0 again (21; in the sim
the cranks' zero comes back to ≤ 0.02° at scale 1, ≤ 0.04° at 0.5). Each is reached by a minimum-jerk move in crank space
(≤ PEAK_SOFT deg/s, ≥ MOVE_S) and held HOLD_S: the holds are what ident/boardcal.py's `stills` finds.

legsd's rules (stewart-platform session, 2026-11-28): a run is a `traj` that starts within 0.5° of where the legs stand, every
theta in 0..100, peak ≤ the run's; its 5 ms write timeout stalls about once per 1–2 min under felix's load and the run is then
aborted with the legs held (`stopped`): so runs of PER_RUN poses, each built from where the legs stand, and an aborted run is
sent again (at most RETRIES times). The legs end at pose 0 and are released there only (gearbox friction holds pose 0; a release
anywhere else is how the legs burst apart on 2026-11-27); anything else: `stop` (brakes, holds) and a person decides.
Kinematic reach only: legsd checks no plate collision; the box was checked corner by corner for reach and branch (all 64).

    uv run python -m ident.boardrun plan [--scale 0.5]            the poses, the thetas, the time: moves nothing
    uv run python -m ident.boardrun go …                           disabled until P3.6 (U14)
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

import numpy as np

from balance.kin import CrankIK
from balance.plant import ASSETS

BOX = np.array([8.0, 8.0, 8.0, 3.0, 3.0, 5.0])  # half-range: x y z mm, roll pitch yaw deg (z about ZMID)
ZMID = 3.0
CORNER = 0.7
DT, MOVE_S, HOLD_S, PEAK_SOFT, PEAK, GATE = 0.01, 3.0, 1.5, 10.0, 40.0, 4.0
PER_RUN = 4
TH_OK = (1.0, 60.0)  # deg: legsd refuses < 0 (horizontal is the hard end)


DISABLED = ("ident.boardrun go: disabled until P3.6 (U14): the legs daemon it drove is retired (04 P1.8); P3.6's "
            "calrun.board.record drives the board's poses through the hub")


def design(scale: float, seed: int = 7) -> np.ndarray:
    b = BOX * scale
    P = [np.zeros(6)]
    for i in range(6):
        for s in (1, -1):
            p = np.zeros(6)
            p[i] = s * b[i]
            P.append(p)
    rng, signs = np.random.default_rng(seed), set()
    while len(signs) < 6:  # six distinct corners, none the mirror of another
        c = tuple(int(v) for v in rng.choice([-1, 1], 6))
        if tuple(-v for v in c) not in signs:
            signs.add(c)
    P += [CORNER * b * np.array(c) for c in sorted(signs)]
    P.append(np.zeros(6))
    out = np.array(P)
    out[1:-1, 2] += ZMID * scale
    return out


def theta_of(q_deg: np.ndarray) -> np.ndarray:
    """The host's crank angle (deg, 0 at pose 0) -> legsd's theta (ident/boardcal.th_q inverted)."""
    return np.array([16 - q if i % 2 == 0 else 16 + q for i, q in enumerate(q_deg)])


def thetas(ik: CrankIK, poses: np.ndarray, steps: int = 20) -> np.ndarray:
    """Each pose's legsd theta, walked from the one before in `steps` (the branch followed, never jumped)."""
    out, q, prev = [], ik.solve(np.zeros(6)), np.zeros(6)
    for p in poses:
        for s in np.linspace(0, 1, steps + 1)[1:]:
            q = ik.solve(prev + s * (p - prev), prev=q)
        out.append(theta_of(np.degrees(q)))
        prev = p
    return np.array(out)


def segment(th0: np.ndarray, targets: np.ndarray) -> np.ndarray:
    """legsd samples (dt DT): from th0, a minimum-jerk move to each target then HOLD_S still."""
    out, a = [np.asarray(th0, float)], np.asarray(th0, float)
    for b in targets:
        T = max(MOVE_S, 1.875 * float(np.abs(b - a).max()) / PEAK_SOFT)
        s = np.arange(1, int(round(T / DT)) + 1) * DT / T
        h = 10 * s ** 3 - 15 * s ** 4 + 6 * s ** 5
        out += list(a + h[:, None] * (b - a))
        out += [b] * int(round(HOLD_S / DT))
        a = b
    return np.array(out)


def main() -> None:
    if sys.argv[1:2] == ["go"]:
        raise SystemExit(DISABLED)
    ap = argparse.ArgumentParser(description=(__doc__ or "").split("\n\n")[0])
    ap.add_argument("step", choices=("plan",))
    ap.add_argument("--scale", type=float, default=0.5)
    ap.add_argument("--rig", type=Path, default=ASSETS / "rig.json")
    a = ap.parse_args()
    ik = CrankIK(json.loads(a.rig.read_text()))
    th = thetas(ik, design(a.scale))
    if th.min() < TH_OK[0] or th.max() > TH_OK[1]:
        raise SystemExit(f"theta {th.min():.1f}..{th.max():.1f} outside {TH_OK}: a smaller --scale")
    if a.step == "plan":
        P = design(a.scale)
        for k, (p, t) in enumerate(zip(P, th)):
            print(f"{k:2d} pose {np.round(p, 1).tolist()}  theta {np.round(t, 2).tolist()}")
        segs = [segment(th[0], th[i:i + PER_RUN]) for i in range(0, len(th), PER_RUN)]
        v = max(np.abs(np.diff(s, axis=0)).max() / DT for s in segs)
        print(f"{len(segs)} runs, {sum(map(len, segs)) * DT:.0f} s of motion, peak {v:.1f} deg/s, crank range "
              f"{np.abs(th - 16).max():.1f} deg from pose 0")
        return


if __name__ == "__main__":
    main()
