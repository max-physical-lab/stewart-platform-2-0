"""Validation of the external cameras (balance/extcam.py) against the camera under the plate: tables and a figure.

    sh tools/lane.sh 8 uv run python -m design.extcam_validate [--seeds 4]    -> design/out/extcam/validation.{json,md,png}

1. σ of the triangulated ball (x, y, z mm, rms over the cameras' common view) at heights over the plate, per layout and
   preset, and the check against catching/observe.py `Stereo`'s closed form on its own geometry.
2. Lead: for drops (Catch's grid, r 0) and Return's INCOMING rows, the time after the release at which the planners' gate
   (n views, σ_vz ≤ 80 mm/s) first holds and the lead before the ball reaches the plate, for the camera under the plate
   (the same filter on its frames, catching/observe.py's visibility) and the rim cameras, median over seeds.
3. Coverage near the impact (the last 100 mm above the plate), the rim cameras' blind spot.
"""

from __future__ import annotations

import argparse
import json
import math
import os
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path as FPath

import numpy as np

from balance.ball import BALLS
from balance.camera import Camera
from balance.extcam import EXT3, RIM_PRESETS, ExtCam, ExtRig, ExtSpec, preset, ring
from balance.exttri import triangulate
from balance.plant import ASSETS
from catching.observe import Onboard, Stereo

from .extcam_sim import jsonable, run
from .extcam_throws import Z_CATCH, Z_RETURN, drops, plate, returns

OUT = FPath(__file__).resolve().parent / "out" / "extcam"
DROP_HS = (0.5, 1.0, 2.0, 4.0)
SENSORS = ["under", "ext3", "ext3_fast", "ext3_ideal", *RIM_PRESETS, "ring3"]  # ring3: the fixed ring, 700 mm out, 500 up, ext3's camera


def rig_of(name: str, pl) -> ExtRig | None:
    if name == "under":
        return None
    if name == "ring3":
        return ring(pl[1] + [0, 0, 43.0], EXT3)
    return preset(name)


def cell(args) -> dict:
    kind, k, sensor, seed = args
    path, pl = (drops(grid=[(DROP_HS[k], 0.0)])[0] if kind == "drop" else returns()[k])
    rig = json.loads((ASSETS / "rig.json").read_text())
    under = (Camera(rig), Onboard.from_rig(rig, Z_CATCH if kind == "drop" else Z_RETURN)) if sensor == "under" else None
    r = run(path, rig_of(sensor, pl), BALLS["golf"], pl, seed=seed, under=under)
    return {"kind": kind, "label": path.label, "sensor": sensor, "seed": seed, **r}


def sigma_table() -> list[dict]:
    """rms σ (x, y, z) of the triangulation by height over the plate's center, per layout/preset (≥ 2 cameras), at the plate pose."""
    out = []
    R, x, top = plate(Z_CATCH)
    for name in ("ext3", "ext3_fast", "ext3_ideal", *RIM_PRESETS, "ring3"):
        rig = rig_of(name, plate(Z_CATCH))
        assert rig is not None
        cams = rig.at(R, x)
        spec = rig.cams[0].spec
        for z in (100, 300, 600, 1000):
            P = np.array([[a, b, top + z] for a in (-100.0, 0.0, 100.0) for b in (-100.0, 0.0, 100.0)])
            seen = rig.seen(P, 21.35, R, x)
            sig, n = [], 0
            for i, p in enumerate(P):
                use = [c for c, ok in zip(cams, seen[:, i]) if ok]
                if len(use) >= 2:
                    uv = np.array([c.project(p)[0] for c in use])
                    sig.append(np.sqrt(np.diag(triangulate(use, uv, spec.noise_px)[1])))
                    n += 1
            out.append({"layout": name, "z": z, "covered": n / len(P), **({"sx": float(np.sqrt(np.mean([s[0] ** 2 for s in sig]))),
                        "sy": float(np.sqrt(np.mean([s[1] ** 2 for s in sig]))), "sz": float(np.sqrt(np.mean([s[2] ** 2 for s in sig])))} if sig else {})})
    return out


def stereo_check() -> dict:
    """Two fixed cameras on catching/observe.py Stereo's geometry (baseline 0.3 m, 1.5 m away, f 914 px, σ 0.3 px): the triangulation's σ
    against its closed form (lateral Z·σ/f, depth Z²·√2·σ/(f·b))."""
    st = Stereo()
    fov = 2 * math.degrees(math.atan(0.5 * math.hypot(1280, 960) / st.f))
    sp = ExtSpec(fov_diag=fov, noise_px=st.sigma_px)
    cams = [ExtCam.look([bx, -st.Z * 1e3, 0.0], [0, 0, 0.0], 0.0, sp) for bx in (-st.baseline * 500, st.baseline * 500)]
    uv = np.array([c.project(np.zeros(3))[0] for c in cams])
    cov = triangulate(cams, uv, st.sigma_px)[1]
    ours = np.sqrt(np.diag(cov))  # x, y (depth), z
    return {"formula_mm": (st.sigma() * 1e3).tolist(), "triangulated_mm": ours.tolist(), "ratio": (ours / (st.sigma() * 1e3)).tolist(), "f_px": sp.f}


def tables(rows: list[dict]) -> str:
    def med(kind, label, sensor, key):
        v = [r[key] for r in rows if r["kind"] == kind and r["label"] == label and r["sensor"] == sensor and r.get(key) is not None]
        return float(np.median(v)) if v else math.nan
    lines = ["| throw | sensor | gate after release (ms) | lead before impact (ms) | touch σ xy (mm) / t (ms) at 100 ms | seen ≥2 cams, last 100 mm |", "|---|---|---|---|---|---|"]
    for kind, label in sorted({(r["kind"], r["label"]) for r in rows}):
        for s in SENSORS:
            g, l = med(kind, label, s, "gate"), med(kind, label, s, "lead")
            lines.append(f"| {label} | {s} | {'never' if math.isnan(g) else f'{g * 1e3:.0f}'} | {l * 1e3:.0f} | {med(kind, label, s, 'touch_xy'):.1f} / "
                         f"{med(kind, label, s, 'touch_t'):.1f} | {'-' if s == 'under' else f'{med(kind, label, s, 'seen_near'):.2f}'} |")
    return "\n".join(lines)


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--seeds", type=int, default=4)
    a = ap.parse_args()
    OUT.mkdir(parents=True, exist_ok=True)
    jobs = [("drop", k, s, sd) for k in range(len(DROP_HS)) for s in SENSORS for sd in range(a.seeds)]
    jobs += [("return", k, s, sd) for k in range(6) for s in SENSORS for sd in range(a.seeds)]
    with ProcessPoolExecutor(int(os.environ.get("SP2_WORKERS", 4))) as ex:
        rows = list(ex.map(cell, jobs))
    sig, st = sigma_table(), stereo_check()
    (OUT / "validation.json").write_text(json.dumps({"sigma": sig, "stereo": st, "rows": rows}, indent=1, default=jsonable))
    md = ["## σ of the triangulated ball (mm rms, ≥ 2 cameras, plate at rest)", "", "| layout | z over plate (mm) | covered | σx | σy | σz |", "|---|---|---|---|---|---|"]
    md += [f"| {r['layout']} | {r['z']} | {r['covered']:.2f} | " + (" | ".join(f"{r[k]:.2f}" for k in ("sx", "sy", "sz")) if "sx" in r else "- | - | -") + " |" for r in sig]
    md += ["", f"Stereo check (catching/observe.py closed form vs triangulation): {st}", "", tables(rows)]
    (OUT / "validation.md").write_text("\n".join(md))
    print("\n".join(md))
    from .extcam_plots import validation_figure  # noqa: PLC0415

    validation_figure(rows, sig, OUT / "validation.png", SENSORS)


if __name__ == "__main__":
    main()
