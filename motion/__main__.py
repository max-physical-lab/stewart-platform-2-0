"""Run any motion on the legs: continuous (wave, brown, chirp, a file) or discrete (points), in pose or θ, capped at --vmax.

    uv run python -m motion wave  --amp 5,5,10,3,3,5 --hz 0.25 --mix 3 --T 30      pose about home (motion_space.json)
    uv run python -m motion brown --amp 5,5,10,3,3,5 --fc 0.5 --T 60 --seed 1
    uv run python -m motion chirp --amp 0,0,8,0,0,0 --f0 0.1 --f1 2 --T 40
    uv run python -m motion points 16 40 16 --space theta --dwell 1        a number: every leg; six (a,b,…): each
    uv run python -m motion points 0,0,30,0,0,0 0,0,30,5,0,0 --space pose
    uv run python -m motion file m.json

Every motion leads in from where the legs are (the daemon's status) and is sent with --vmax as its speed cap (deg/s of crank,
default 250), the one limit; --gate G stops it when a leg lags its command by G deg (off by default). --dry: build and print,
send nothing (--from θ when no daemon answers); --out F: also write {"dt", "theta"}. The legs must be Enabled (lg on) first."""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

import numpy as np

from host.legs.safety import TRAJ_TH_MAX

from . import send, shape, sources
from .pose import PoseMap, home_pose

CONT = ("wave", "brown", "chirp")
SEG = 401  # samples of a pose segment before it is timed


def six(s: str) -> np.ndarray:
    v = np.array([float(x) for x in s.split(",")])
    if len(v) not in (1, 6):
        raise argparse.ArgumentTypeError(f"{s!r}: one number or six")
    return np.broadcast_to(v, 6).copy()


def parser() -> argparse.ArgumentParser:
    ap = argparse.ArgumentParser(prog="python -m motion", description=(__doc__ or "").split("\n\n")[0])
    sub = ap.add_subparsers(dest="kind", required=True)
    common = argparse.ArgumentParser(add_help=False)
    common.add_argument("--space", choices=("pose", "theta"), default=None, help="pose (default for wave/brown/chirp) or theta")
    common.add_argument("--center", type=six, help="the centre of a continuous motion (default: home pose / the legs' θ)")
    common.add_argument("--vmax", type=float, default=shape.VMAX, help="deg/s of crank: the speed cap (default %(default)g)")
    common.add_argument("--dt", type=float, default=shape.DT)
    common.add_argument("--gate", type=float, help="deg: stop when a leg lags its command by more (default: never)")
    common.add_argument("--url", help="the legs daemon (default: the endpoint table's legsd)")
    common.add_argument("--rig", type=Path, help="rig.json for the IK (default web/assets/rig.json)")
    common.add_argument("--from", dest="start", type=six, help="θ the legs are at (default: the daemon's status)")
    common.add_argument("--dry", action="store_true", help="build and print only")
    common.add_argument("--out", type=Path, help="write {dt, theta} here")
    for k in CONT:
        p = sub.add_parser(k, parents=[common])
        p.add_argument("--amp", type=six, required=True, help="peak offset per axis (mm, deg) or leg (deg)")
        p.add_argument("--T", type=float, default=30.0, help="s")
        p.add_argument("--ramp", type=float, default=2.0, help="s of fade in and out")
        if k == "wave":
            p.add_argument("--hz", type=six, required=True)
            p.add_argument("--mix", type=int, default=1, help="sines per axis (f, fφ, fφ², …)")
        if k == "brown":
            p.add_argument("--fc", type=float, default=0.5, help="Hz: the low-pass")
        if k in ("wave", "brown"):
            p.add_argument("--seed", type=int, default=0)
        if k == "chirp":
            p.add_argument("--f0", type=float, required=True)
            p.add_argument("--f1", type=float, required=True)
    p = sub.add_parser("points", parents=[common])
    p.add_argument("targets", type=six, nargs="+")
    p.add_argument("--dwell", type=float, default=0.0, help="s at each point")
    p = sub.add_parser("file", parents=[common])
    p.add_argument("path", type=Path)
    return ap


def pose_points(pm: PoseMap, poses: list[np.ndarray], vmax: float, dt: float, dwell: float) -> np.ndarray:
    """Pose waypoints: each segment a minimum-jerk path in pose space, solved to θ, then timed so its fastest crank is the cap."""
    u = shape.minjerk(np.linspace(0, 1, SEG))[:, None]
    th = pm.theta(np.concatenate([a + (b - a) * u for a, b in zip(poses, poses[1:])]))
    segs = []
    for i in range(len(poses) - 1):
        s, _ = shape.cap(th[SEG * i: SEG * (i + 1)], dt, vmax, fit=True)
        segs += [s if i == 0 else s[1:], np.repeat(s[-1:], int(round(dwell / dt)), 0)]
    return np.concatenate(segs)


def build(a, now: np.ndarray) -> tuple[np.ndarray, float]:
    """(the motion's θ path, without the lead-in from `now`; the stretch the cap needed)."""
    space = a.space or ("theta" if a.kind == "points" else "pose")
    if a.kind == "file":
        d = sources.load(a.path)
        if "points" in d:
            a.kind, a.targets, a.dwell, space = "points", list(d["points"]), d.get("dwell", 0.0), d.get("space", "theta")
        elif "pose" in d:
            return shape.cap(shape.resample(PoseMap.load(a.rig).theta(d["pose"]), d["dt"], a.dt), a.dt, a.vmax)
        else:
            return shape.cap(shape.resample(d["theta"], d["dt"], a.dt), a.dt, a.vmax)
    pm = PoseMap.load(a.rig) if space == "pose" else None
    if a.kind == "points":
        ts = [np.asarray(t, float) for t in a.targets]
        if pm is not None:
            return pose_points(pm, ts, a.vmax, a.dt, a.dwell) if len(ts) > 1 else pm.theta(ts[0][None]), 1.0
        return shape.points(ts[0], ts[1:], a.vmax, a.dt, a.dwell), 1.0
    off = {"wave": lambda: sources.wave(a.T, a.dt, a.amp, a.hz, a.mix, a.seed, a.ramp),
           "brown": lambda: sources.brown(a.T, a.dt, a.amp, a.fc, a.seed, a.ramp),
           "chirp": lambda: sources.chirp(a.T, a.dt, a.amp, a.f0, a.f1, a.ramp)}[a.kind]()
    center = a.center if a.center is not None else (home_pose() if pm is not None else now)
    return shape.cap(pm.theta(center + off) if pm is not None else center + off, a.dt, a.vmax)


def main(argv=None) -> int:
    a = parser().parse_args(argv)
    base = a.url or send.url()
    now = a.start
    if now is None:
        try:
            now = np.asarray(send.status(base)["theta"], float)
        except OSError as e:
            if not a.dry:
                raise SystemExit(f"{base}: {e} (the daemon is not answering)") from None
            now = np.full(6, 16.0)
    try:
        body, k = build(a, now)
    except ValueError as e:
        raise SystemExit(str(e)) from None
    path = shape.lead_in(now, body, a.vmax, a.dt)
    lead = (len(path) - len(body)) * a.dt
    print(f"{a.kind}: {(len(body) - 1) * a.dt:.1f} s after a {lead:.1f} s lead-in from {np.round(now, 1).tolist()}; peak {shape.speed(body, a.dt):.1f}"
          f" deg/s (cap {a.vmax:g}{f', slowed ×{k:.2f}' if k > 1 else ''}), θ {path.min():.1f}..{path.max():.1f}")
    if path.min() < 0 or path.max() > TRAJ_TH_MAX:
        print(f"note: the legs daemon refuses θ outside 0..{TRAJ_TH_MAX:g}")
    if a.out:
        a.out.write_text(json.dumps({"dt": a.dt, "theta": np.round(path, 4).tolist()}))
    if a.dry:
        return 0
    r = send.run(base, path, a.dt, a.vmax, a.gate)
    print(f"{r.get('phase')}: {json.dumps(r.get('stat'))} {r.get('file') or ''}")
    return 0 if r.get("phase") == "done" else 1


if __name__ == "__main__":
    sys.exit(main())
