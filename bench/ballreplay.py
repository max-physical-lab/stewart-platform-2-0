"""The SIM ball on a recorded REAL run's own plate motion, beside the real ball: does it roll and stay as the real one did?

    uv run python -m bench.ballreplay TAPE... [-o DIR] [--rig FILE] [--calib FILE] [--level LX,LY]

A plate body follows the tape's measured pose (encoders' FK + trim); the ball is the plant's own (plant/ballbody.py add_ball,
plant/rolling.py), started from the measured one, open loop: every 0.5 s window in which the real ball rolls, and every rest of
0.5 s and longer (held on until the real ball leaves, or the rest ends). Beside it `old`: MuJoCo's own rolling friction at the
same coefficient, the model before plant/rolling.py. `--level` (deg): the plate's level about x and y, gravity's direction in the
base frame (docs/simulation.md)."""

from __future__ import annotations

import argparse
import json
import math
from dataclasses import replace
from pathlib import Path
from typing import Any

import mujoco
import numpy as np
from scipy.interpolate import CubicSpline
from scipy.signal import savgol_filter
from scipy.spatial.transform import Rotation

from bench import inputs
from bench.ballrun import ball_frames, camera_tau
from core.rig import physics
from core.units import G_M, MM
from host.session.host import Host
from host.tapes.runlog import RunLog
from hw.ball import BALLS, Ball
from hw.camera import Camera
from kin.crank import pose_rotation
from plant import rolling
from plant.ballbody import add_ball, unpark

H = 5e-4  # s: the replay's step (the plant's coarse macro)
WINDOW, STILL_S = 0.5, 0.5  # s
MOVING, STILL = 30.0, 5.0  # mm/s
LEFT_MM = 3.0  # a ball this far from where it rested has left
SINK = 6e-5  # m: a resting ball's depth in the plate at contact_w 400 (g/w²)


def load(path: Path, cam: Camera, rig: dict, radius_mm: float) -> dict:
    """{t, xy}: the ball's centre on the plate (mm, NaN unseen) per ball frame; {pt, pose}: the measured pose at 200 Hz, each
    read taken at its own stamp (a tick's row holds the last one, up to 0.5 s old on the tapes before #755: not the plate's motion)."""
    run, rec = RunLog.read_tape(path)
    trim = np.asarray((rec.end or {}).get("trim") or np.zeros(6), float)
    host, center = Host(rig), np.asarray(rig["platform"]["center"], float)
    pt = run.tick_t[::4]
    q = np.column_stack([np.interp(pt, *run.reads(leg)) for leg in range(6)]) + trim
    pose = savgol_filter(np.array([host.fk(x) for x in q]), 9, 3, axis=0)  # the encoders' quantum, 45 ms
    keep = ball_frames(run, camera_tau(rec.header))
    t = np.asarray(run.frame_truth_t, float)[keep]
    at = CubicSpline(pt, pose)(np.clip(t, pt[0], pt[-1]))
    xy = np.full((len(t), 2), np.nan)
    for i, k in enumerate(keep):
        if run.frame_px[k] is not None:
            xy[i] = cam.backproject(
                np.asarray(run.frame_px[k][0]), pose_rotation(*at[i, 3:]), center + at[i, :3], radius_mm
            )[:2]
    ok = np.isfinite(xy[:, 0]) & (t >= pt[0]) & (t <= pt[-1])
    return {"name": path.name.split(".")[0], "t": t[ok], "xy": xy[ok], "pt": pt, "pose": pose, "center": center}


def velocity(t: np.ndarray, xy: np.ndarray, half: float) -> np.ndarray:
    """mm/s by a line through ±half s (NaN: fewer than 5 frames)."""
    v = np.full_like(xy, np.nan)
    for i in range(len(t)):
        a, b = np.searchsorted(t, t[i] - half), np.searchsorted(t, t[i] + half, side="right")
        if b - a >= 5:
            v[i] = np.polyfit(t[a:b] - t[i], xy[a:b], 1)[0]
    return v


def spans(t: np.ndarray, good: np.ndarray, least: float, most: float) -> list[tuple[int, int]]:
    """Runs [i, j] of good frames without a gap, `least`..`most` s long (a longer one is cut)."""
    out, i = [], 0
    while i < len(t):
        j = i
        while good[i] and j + 1 < len(t) and good[j + 1] and t[j + 1] - t[j] < 0.05 and t[j + 1] - t[i] <= most:
            j += 1
        if good[i] and t[j] - t[i] >= least:
            out.append((i, j))
        i = j + 1
    return out


class Scene:
    """A plate that moves as told and the plant's ball on it."""

    def __init__(self, ball: Ball, rig: dict):
        ball = replace(
            ball, relief=0.0
        )  # which way the real ball lay is not on the tape, so neither is its relief's push
        self.ball, self.r = ball, ball.radius
        self.top = Camera(rig).plate_top * MM
        rp = float(rig["platform"]["radius"]) * MM
        spec = mujoco.MjSpec()
        spec.option.timestep, spec.option.cone = H, mujoco.mjtCone.mjCONE_ELLIPTIC
        spec.option.integrator = mujoco.mjtIntegrator.mjINT_IMPLICITFAST
        plate: Any = spec.worldbody.add_body(name="plate", gravcomp=1)
        plate.add_freejoint(name="plate")
        plate.add_geom(
            name="plate",
            type=mujoco.mjtGeom.mjGEOM_CYLINDER,
            size=[rp, 0.003, 0],
            pos=[0, 0, self.top - 0.003],
            mass=1e3,
        )
        add_ball(spec, ball)
        self.m = spec.compile()
        unpark(self.m, ball)
        self.d = mujoco.MjData(self.m)
        g, b, pj = self.m.geom("ball").id, self.m.body("ball").id, self.m.joint("plate")
        bj = self.m.joint("ball")
        self.g, self.a, self.o = g, int(bj.qposadr[0]), int(bj.dofadr[0])
        self.pa, self.po = int(pj.qposadr[0]), int(pj.dofadr[0])
        self.HB = np.array([self.o, self.a, g, b, self.m.body("plate").id, self.po, self.pa], np.int64)
        self.B = np.concatenate([np.zeros(rolling.FS), rolling.constants(ball)])
        self.B[rolling.MASS], self.B[rolling.TOP] = ball.mass, self.top
        self.B[rolling.RP], self.B[rolling.RIN] = rp + self.r, rp - self.r
        self.B[rolling.KI] = ball.k

    def run(
        self,
        d: dict,
        t0: float,
        ts: np.ndarray,
        p0: np.ndarray,
        v0: np.ndarray,
        level: tuple[float, float],
        law: str,
        laid: bool = False,
    ) -> np.ndarray:
        """The ball's (x, y) on the plate (mm) at the times `ts` (≥ t0), from p0 at v0 (plate frame, mm, mm/s) at t0.
        law: "new" (plant/rolling.py) or "old" (MuJoCo's rolling friction). laid: the ball has lain there, else it has just
        stopped or rolls."""
        m, dd, a, o, pa, po = self.m, self.d, self.a, self.o, self.pa, self.po
        pose = CubicSpline(d["pt"], d["pose"])
        lx, ly = np.radians(level)
        up = np.array([ly, -lx, 1.0])
        m.opt.gravity[:] = -G_M * up / np.linalg.norm(up)
        m.geom_friction[self.g] = [self.ball.mu_s, self.ball.spin, 0.0 if law == "new" else self.ball.roll]
        hits = np.zeros(rolling.NH)

        def plate(t):
            p = pose(t)
            return (d["center"] + p[:3]) * MM, Rotation.from_matrix(pose_rotation(*p[3:]))

        def set_plate(t):
            X, R = plate(t)
            X1, R1 = plate(t + H)
            dd.qpos[pa : pa + 3], dd.qpos[pa + 3 : pa + 7] = X, R.as_quat(scalar_first=True)
            dd.qvel[po : po + 3], dd.qvel[po + 3 : po + 6] = (X1 - X) / H, (R.inv() * R1).as_rotvec() / H
            return X, R

        mujoco.mj_resetData(m, dd)
        X, R = set_plate(t0)
        n, w = R.apply([0, 0, 1.0]), R.apply(dd.qvel[po + 3 : po + 6])
        local = np.array([p0[0] * MM, p0[1] * MM, self.top + self.r - SINK])
        rel = R.apply([v0[0] * MM, v0[1] * MM, 0.0])
        dd.qpos[a : a + 3], dd.qpos[a + 3 : a + 7] = X + R.apply(local), [1, 0, 0, 0]
        dd.qvel[o : o + 3] = dd.qvel[po : po + 3] + np.cross(w, R.apply(local)) + rel
        dd.qvel[o + 3 : o + 6] = w + np.cross(n, rel) / self.r  # rolling on the plate
        if law == "new":  # (at rest its springs already carry gravity's pull along the plate: static equilibrium)
            hits[rolling.STATE], hits[rolling.AGE] = 1.0, rolling.LAID if laid else 0.0
            rolling.load(hits, self.B, local[:2], R.inv().apply(m.opt.gravity)[:2] / G_M * (not np.any(v0)))
        b, out, t, k = self.m.body("ball").id, np.zeros((len(ts), 2)), t0, 0
        while k < len(ts):
            X, R = set_plate(t)
            dd.xfrc_applied[b] = 0
            if law == "new":
                rolling.apply(hits, dd.qpos, dd.qvel, self.B, self.HB, m.opt.gravity, dd.xfrc_applied, H)
            while k < len(ts) and ts[k] <= t + H / 2:
                out[k] = R.inv().apply(dd.qpos[a : a + 3] - X)[:2] / MM
                k += 1
            mujoco.mj_step(m, dd)
            t += H
        return out


def rolls(scene: Scene, d: dict, level, law: str) -> list[dict]:
    """Each window the real ball rolls through: the SIM's error at its end and the mean of the real and SIM travel."""
    t, xy = d["t"], d["xy"]
    v = velocity(t, xy, 0.05)
    good = (np.linalg.norm(v, axis=1) > MOVING) & (np.hypot(*xy.T) < 100)
    out = []
    for i, j in spans(t, good, 0.8 * WINDOW, WINDOW):
        sim = scene.run(d, t[i], t[i : j + 1], xy[i], v[i], level, law)
        err = np.linalg.norm(sim - xy[i : j + 1], axis=1)
        out.append(
            {
                "tape": d["name"],
                "t": t[i : j + 1] - t[i],
                "real": xy[i : j + 1],
                "sim": sim,
                "err_end": float(err[-1]),
                "err_rms": float(np.sqrt(np.mean(err**2))),
            }
        )
    return out


def holds(scene: Scene, d: dict, level, law: str) -> list[dict]:
    """Each rest of the real ball: how long it stayed (None: it never left within the run) and how long the SIM one did from the
    same rest, over the same span plus 0.5 s."""
    t, xy = d["t"], d["xy"]
    speed = np.linalg.norm(velocity(t, xy, 0.08), axis=1)
    out = []
    for i, j in spans(t, speed < STILL, STILL_S, math.inf):
        rest = np.median(xy[i : j + 1], axis=0)
        end = int(np.searchsorted(t, t[j] + 0.5))
        sim = scene.run(d, t[i], t[i:end], rest, np.zeros(2), level, law, laid=i == 0)  # (the tape begins with it)
        real_left = first_left(t[i:end], xy[i:end], rest)
        out.append(
            {
                "tape": d["name"],
                "start": float(t[i] - d["pt"][0]),
                "r_mm": float(np.hypot(*rest)),
                "span": float(t[end - 1] - t[i]),
                "real_left": real_left,
                "sim_left": first_left(t[i:end], sim, rest),
            }
        )
    return out


def first_left(t: np.ndarray, xy: np.ndarray, rest: np.ndarray) -> float | None:
    away = np.linalg.norm(xy - rest, axis=1) > LEFT_MM
    return float(t[np.argmax(away)] - t[0]) if away.any() else None


def score(r: list[dict], h: list[dict]) -> dict:
    end = np.array([w["err_end"] for w in r])
    held = [x for x in h if x["real_left"] is None]
    left = [x for x in h if x["real_left"] is not None]
    both = [abs(x["sim_left"] - x["real_left"]) for x in left if x["sim_left"] is not None]
    return {
        "rolling_windows": len(r),
        "err_end_mm_median_p90": [round(float(np.median(end)), 2), round(float(np.percentile(end, 90)), 2)]
        if r
        else None,
        "rests_real_held": len(held),
        "rests_sim_held_too": sum(x["sim_left"] is None for x in held),
        "rests_real_left": len(left),
        "rests_sim_left_too": len(both),
        "leave_time_error_s_median": round(float(np.median(both)), 2) if both else None,
    }


def figure(cases: dict[str, tuple[list, list]], path: Path) -> None:
    """The rolling windows' end errors (CDF) and every held rest's SIM departure."""
    from bench.plots import TAB, fig_ax, finish  # lazy: matplotlib

    fig, ax = fig_ax()
    for color, (label, (r, _)) in zip(TAB, cases.items(), strict=False):
        if not r:
            continue
        e = np.sort([w["err_end"] for w in r])
        ax.plot(e, np.arange(1, len(e) + 1) / len(e), color=color, label=label)
    ax.set_xlim(0, 20)
    finish(
        fig,
        ax,
        path,
        "rolling_error",
        "SIM ball error after 0.5 s",
        "position error (mm)",
        "fraction of windows",
        loc="lower right",
    )
    fig, ax = fig_ax()
    for color, (label, (_, h)) in zip(TAB, cases.items(), strict=False):
        held = [x for x in h if x["real_left"] is None]
        still = np.linspace(0, 3, 301)
        ax.plot(
            still,
            [
                np.mean([x["sim_left"] is None or x["sim_left"] > s for x in held if x["span"] >= s] or [np.nan])
                for s in still
            ],
            color=color,
            label=label,
        )
    ax.set_ylim(0, 1.05)
    finish(
        fig,
        ax,
        path,
        "rest_held",
        "SIM ball at the real rests",
        "time into the rest (s)",
        "fraction still resting",
        loc="lower left",
    )


def main(argv: list[str] | None = None) -> None:
    ap = argparse.ArgumentParser(prog="bench.ballreplay", description="The SIM ball on a recorded run's plate motion.")
    ap.add_argument("tape", nargs="+", help="tape files or record names")
    ap.add_argument("-o", "--out", type=Path, help="write score.json and the figures here")
    inputs.add_args(ap)
    ap.add_argument("--ball", default="tennis", choices=list(BALLS))
    ap.add_argument("--level", default="0,0", help="deg about x,y")
    a = ap.parse_args(argv)
    ball = BALLS[a.ball]
    got = [inputs.of(n, a.rig, a.calib) for n in a.tape]  # (each run's rig and camera: its record's)
    if len({json.dumps(physics(g.rig), sort_keys=True) for g in got}) > 1:
        raise SystemExit("these tapes ran on different rigs: replay them apart (one plate per scene)")
    lx, ly = (float(x) for x in a.level.split(","))
    level = (lx, ly)
    scene = Scene(ball, got[0].rig)
    data = [load(g.file, g.cam, g.rig, ball.radius / MM) for g in got]
    models: dict[str, tuple[str, tuple[float, float]]] = {
        "old": ("old", (0.0, 0.0)),
        "new, level plate": ("new", (0.0, 0.0)),
    }
    if level != (0.0, 0.0):
        models[f"new, level ({level[0]:+.2f}, {level[1]:+.2f}) deg"] = ("new", level)
    cases = {}
    for label, (law, lv) in models.items():
        cases[label] = (
            [w for d in data for w in rolls(scene, d, lv, law)],
            [x for d in data for x in holds(scene, d, lv, law)],
        )
    scores = {label: score(*c) for label, c in cases.items()}
    print(json.dumps(scores, indent=1))
    if a.out is not None:
        a.out.mkdir(parents=True, exist_ok=True)
        (a.out / "score.json").write_text(json.dumps(scores, indent=1) + "\n")
        figure(cases, a.out)


if __name__ == "__main__":
    main()
