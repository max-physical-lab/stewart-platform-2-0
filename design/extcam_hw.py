"""What three cameras on the plate's rim cost the machine: rotational inertia and clearance (balance/extcam.py `rim`).

    sh tools/lane.sh 8 uv run python -m design.extcam_hw [--poses 400]   -> design/out/extcam/hw.{json,md}

1. Inertia: the plate with its six bolted mounts (stewart.xml, read as built, not changed) about its centre of mass, against
   three cameras of `CAM_G` grams (board + lens + holder + cable, ASSUMED 15 / 20 / 25 g) as point masses at their mounts: the
   increase of Ixx, Iyy (tilt) and Izz (yaw), and of the mass.
2. Clearance: each camera is a box (BOARD × BOARD × DEPTH, the pinhole at its front face, camera.md: the board is 38 mm square)
   in the plate frame. Over poses sampled in the task box (±25 mm, tilt ≤ 15°, yaw ≤ 20°) and the strike tilts (17–30°, Return)
   that the machine solves (space/platform.py), the least distance (space/collide.py meshes, coal) from the box to every
   part that is not bolted to the plate: legs, rods, frame. The mounts and the plate move with the camera and are not counted.
"""

from __future__ import annotations

import argparse
import json
import math
from pathlib import Path as FPath

import coal  # pyright: ignore[reportMissingImports]
import mujoco
import numpy as np

from balance.extcam import RIM_PRESETS, preset
from balance.plant import ASSETS
from space.collide import Collider
from space.platform import Placement, Platform
from space.scene import load_scene

OUT = FPath(__file__).resolve().parent / "out" / "extcam"
CAM_G = (15.0, 20.0, 25.0)  # g per camera with its mount (ASSUMED: the listing gives no mass)
BOARD, DEPTH = 38.0, 25.0  # mm: the board is 38 mm square (camera.md); lens and holder behind the pinhole add to DEPTH
NEAR = 60.0  # mm: parts farther than this from a camera's box are not asked


def plate_inertia() -> tuple[float, np.ndarray]:
    """(mass kg, 3×3 inertia about its centre of mass, kg·m²) of the plate body and the six mounts welded to it, at qpos0."""
    m = mujoco.MjModel.from_xml_path(str(ASSETS / "stewart.xml"))  # pyright: ignore[reportAttributeAccessIssue]
    d = mujoco.MjData(m)  # pyright: ignore[reportAttributeAccessIssue]
    mujoco.mj_forward(m, d)  # pyright: ignore[reportAttributeAccessIssue]
    ids = [mujoco.mj_name2id(m, mujoco.mjtObj.mjOBJ_BODY, n) for n in ["plate"] + [f"mount{i}" for i in range(6)]]  # pyright: ignore[reportAttributeAccessIssue]
    mass = np.array([m.body_mass[i] for i in ids])
    com = (mass[:, None] * np.array([d.xipos[i] for i in ids])).sum(0) / mass.sum()
    I = np.zeros((3, 3))
    for i, mi in zip(ids, mass):
        R = d.ximat[i].reshape(3, 3)
        r = d.xipos[i] - com
        I += R @ np.diag(m.body_inertia[i]) @ R.T + mi * (np.dot(r, r) * np.eye(3) - np.outer(r, r))
    return float(mass.sum()), I


def added(rig, grams: float, com_plate: float) -> np.ndarray:
    """Inertia (kg·m²) of the cameras as point masses about the plate frame's axes (plate-frame origin ≈ the plate's centre)."""
    I = np.zeros((3, 3))
    for c in rig.cams:
        r = (c.pos - [0, 0, com_plate]) * 1e-3
        I += grams * 1e-3 * (np.dot(r, r) * np.eye(3) - np.outer(r, r))
    return I


def box_of(cam, R, x) -> coal.Transform3s:
    """The camera's box at plate rotation R, origin x: a box DEPTH deep behind the pinhole, as coal sees it (centre transform)."""
    cw = cam.world(R, x)
    Rb = cw.rot.T  # columns: right, down, forward in the world
    return coal.Transform3s(Rb, cw.pos - Rb[:, 2] * DEPTH / 2)


def poses(n: int, seed: int = 0) -> list[tuple[str, list]]:
    rng = np.random.default_rng(seed)
    out = []
    for k in range(n):
        strike = k % 4 == 3
        tilt = rng.uniform(17, 30) if strike else rng.uniform(0, 15)
        phi = rng.uniform(0, 2 * math.pi)
        roll, pitch = tilt * math.cos(phi), tilt * math.sin(phi)
        out.append(("strike" if strike else "task", [*rng.uniform(-25, 25, 2), rng.uniform(15, 100), roll, pitch, rng.uniform(-20, 20)]))
    return out


def clearance(names: list[str], n: int) -> dict:
    scene = load_scene()
    C, P, place = Collider(scene), Platform(scene.rig), Placement(scene.rig)
    movable = [i for i, p in enumerate(C.parts) if p["m"].group != "platform"]
    box = coal.Box(BOARD, BOARD, DEPTH)
    req, res = coal.DistanceRequest(), coal.DistanceResult()
    out = {nm: {"min": math.inf, "part": None, "by_class": {}} for nm in names}
    solved = {"task": 0, "strike": 0, "tried": {"task": 0, "strike": 0}}
    for kind, pose in poses(n):
        solved["tried"][kind] += 1
        P.reset()
        r = P.solve(pose)
        if not r.ok:
            continue
        solved[kind] += 1
        st = place.pose_state(r)
        R, t = C.placed(st)
        Rp, tp = r.Tp
        x = Rp @ P.center + tp
        lo, hi = C.boxes(R, t, NEAR)
        for nm in names:
            best = (math.inf, None)
            for cam in preset(nm).cams:
                tf = box_of(cam, Rp, x)
                c = np.array(tf.getTranslation())
                for i in movable:  # world AABB of the part against the box's bounding sphere first
                    if np.any(c < lo[i]) or np.any(c > hi[i]):
                        continue
                    res.clear()
                    coal.distance(box, tf, C.parts[i]["bvh"], coal.Transform3s(R[i], t[i]), req, res)
                    best = min(best, (res.min_distance, C.parts[i]["name"]), key=lambda e: e[0])
            o = out[nm]
            o["by_class"].setdefault(kind, []).append(best[0])
            if best[0] < o["min"]:
                o["min"], o["part"] = best[0], best[1]
    for o in out.values():
        o["by_class"] = {k: {"min": float(min(v)), "p5": float(np.percentile(v, 5)), "n": len(v)} for k, v in o["by_class"].items()}
    return {"layouts": out, "solved": solved}


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--poses", type=int, default=400)
    a = ap.parse_args()
    OUT.mkdir(parents=True, exist_ok=True)
    mass, I = plate_inertia()
    names = ["ext3", *RIM_PRESETS]
    inertia = {nm: {f"{g:g} g": {"mass_pct": 100 * 3 * g * 1e-3 / mass, "Ixx_pct": 100 * added(preset(nm), g, 0.0)[0, 0] / I[0, 0],
                                  "Iyy_pct": 100 * added(preset(nm), g, 0.0)[1, 1] / I[1, 1], "Izz_pct": 100 * added(preset(nm), g, 0.0)[2, 2] / I[2, 2]}
                      for g in CAM_G} for nm in names}
    clr = clearance(names, a.poses)
    data = {"plate_mass_g": mass * 1e3, "plate_inertia_kgm2": I.tolist(), "inertia": inertia, **clr}
    (OUT / "hw.json").write_text(json.dumps(data, indent=1, default=float))
    md = [f"Plate with mounts: {mass * 1e3:.0f} g; I = diag({I[0, 0]:.3e}, {I[1, 1]:.3e}, {I[2, 2]:.3e}) kg·m² about its centre of mass.", "",
          "| layout | camera mass | mass | Ixx | Iyy | Izz |", "|---|---|---|---|---|---|"]
    md += [f"| {nm} | {g} | +{v['mass_pct']:.1f} % | +{v['Ixx_pct']:.1f} % | +{v['Iyy_pct']:.1f} % | +{v['Izz_pct']:.1f} % |" for nm, d in inertia.items() for g, v in d.items()]
    md += ["", f"Poses solved: {clr['solved']}", "", "| layout | least distance, box to a part not on the plate (mm) | nearest part | task poses: min / p5 | strike poses: min / p5 |", "|---|---|---|---|---|"]
    for nm, o in clr["layouts"].items():
        cl = o["by_class"]
        md.append(f"| {nm} | {o['min']:.1f} | {o['part']} | " + " | ".join(f"{cl[k]['min']:.1f} / {cl[k]['p5']:.1f}" if k in cl else "-" for k in ("task", "strike")) + " |")
    (OUT / "hw.md").write_text("\n".join(md))
    print("\n".join(md))


if __name__ == "__main__":
    main()
