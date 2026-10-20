"""The best layout of three plate-rim cameras (balance/extcam.py `rim`): the cheap proxy and its search.

    sh tools/lane.sh 16 uv run python -m design.extcam_layout [--stages 123] [--sens 12]   -> design/out/extcam/layouts.{json,md,png}

The proxy needs no plant: the nominal ball flies a throw (design/extcam_throws.py: Catch's drops, Return's INCOMING rows,
throws from the side), the cameras on the level plate see it or not (balance/extvis.py occluders: the plate, the six leg mounts,
the other cameras), the real flight filter (host/flight.py) takes their rays in order of arrival, noise-free (the covariance
is what is wanted; the filter's own are the planners' gate), and design/extcam_sim.py `run` reads off, per throw: the lead (impact
− the time n_min views and σ_vz ≤ 80 mm/s first hold), the touch point's σ from what had reached the host 100 ms before it,
and the share of the last 100 mm above the plate seen by ≥ 2 cameras. `tilt` is the same coverage on straight approaches to the
plate at 0, 17 and 30° from its normal (Return's strike tilts the plate under the ball), from every side.

Variables (symmetric ring first): the azimuth of camera 0 (az0; the leg mounts leave the sectors 0–60° + 120°·k free), each
camera's elevation of the optical axis (0 horizon toward the center, 90 straight up, > 90 leaning out), the lens
(balance/extcam.py LENSES), the mode (resolution@fps, ASSUMED beyond 1280×960@120) and roll (0 landscape, 90 portrait).
Score J = 0.40·L + 0.15·F100 + 0.15·near + 0.15·tilt + 0.15·1/(1 + touch σ/10 mm), L the mean of min(lead, 0.4 s)/0.4 s,
F100 the share of throws with ≥ 100 ms of lead; the components are kept so J can be re-weighted.
Constraints: mounts ≥ 15° from a leg mount's azimuth (the camera body is 40 mm wide at 150 mm out); USB: the buses the mode
needs (MJPEG 0.15 B/px, 24.6 MB/s isochronous a USB 2.0 bus, ASSUMED); a camera in another's field of view is flagged (glare).
"""

from __future__ import annotations

import argparse
import functools
import itertools
import json
import math
import os
from concurrent.futures import ProcessPoolExecutor
from dataclasses import asdict, dataclass, replace
from pathlib import Path as FPath

import numpy as np

from balance.ball import BALLS
from balance.extcam import EXT3, LENSES, MODES, RIM_PRESETS, USB2_ISO, ExtRig, rim, ring
from balance.extvis import POSTS, PLATE_TOP

from .extcam_sim import jsonable, run
from .extcam_throws import Z_CATCH, drops, plate, returns, sides

OUT = FPath(__file__).resolve().parent / "out" / "extcam"
CAP = 0.4  # s: lead beyond this is not worth more
THROWS_DROP = [(0.3, 0.0), (0.5, 0.0), (1.0, 0.0), (2.0, 0.0), (4.0, 0.0), (1.0, 120.0)]
THROWS_SIDE = [(1.0, 20.0, 0.3), (2.0, 45.0, 1.0), (2.0, 20.0, 0.3)]
WEIGHTS = {"L": 0.40, "F100": 0.15, "near": 0.15, "tilt": 0.15, "touch": 0.15}


@dataclass(frozen=True)
class Layout:
    az0: float = 30.0
    elev: tuple = (45.0, 45.0, 45.0)
    lens: str = "2.4mm/102°"
    mode: str = "1280x960@120"
    roll: float = 0.0
    height: float = 10.0
    radius: float = 150.0
    az: tuple | None = None  # explicit azimuths (deg), one per camera (any count): instead of 3 at az0 + 120°·k

    @staticmethod
    def of(name: str) -> "Layout":
        """The layout of a balance/extcam.py RIM_PRESETS entry."""
        kw = RIM_PRESETS[name]
        return Layout(az0=kw["az0"], elev=(kw["elev"],) * 3, mode=kw["mode"], roll=kw["roll"], lens=kw.get("lens", "2.4mm/102°"))

    def spec(self):
        return EXT3.mode(self.mode).lens(self.lens)

    def rig(self) -> ExtRig:
        return rim(self.spec(), 3, self.az0, self.radius, self.height, roll=self.roll, elev=self.elev, az=self.az)

    def label(self) -> str:
        e = self.elev[0] if len(set(self.elev)) == 1 else "/".join(f"{x:g}" for x in self.elev)
        where = f"az{self.az0:g}" if self.az is None else "az[" + "/".join(f"{a:g}" for a in self.az) + "]"
        return f"{where} el{e} {self.lens} {self.mode} r{self.roll:g} h{self.height:g} R{self.radius:g}"


@functools.cache
def scenarios():
    d = drops(grid=THROWS_DROP)
    s = sides(grid=THROWS_SIDE)
    return d + returns() + s


def tilt_coverage(rig: ExtRig) -> dict:
    """Share (weight 1 within 300 mm of the touch, 0.5 beyond to 600) of ball positions on straight approaches to the plate
    seen by ≥ 2 cameras: approach tilted 0 / 17 / 30° from the normal, from 8 azimuths, touching at the center or 70 mm out."""
    r, out = BALLS["golf"].radius * 1e3, {}
    s = np.arange(20.0, 600.0, 20.0)
    w = np.where(s < 300, 1.0, 0.5)
    for th in (0.0, 17.0, 30.0):
        num = den = 0.0
        for phi in np.arange(0, 360, 45.0):
            u = np.array([math.sin(math.radians(th)) * math.cos(math.radians(phi)), math.sin(math.radians(th)) * math.sin(math.radians(phi)),
                          math.cos(math.radians(th))])
            for off in (0.0, 70.0):
                c = off * np.array([math.cos(math.radians(phi)), math.sin(math.radians(phi)), 0.0])
                P = c + np.array([0, 0, PLATE_TOP + r]) + s[:, None] * u
                ok = rig.seen(P, r)  # plate-frame points on a plate at the origin, level
                num += float((w * (ok.sum(0) >= 2)).sum())
                den += float(w.sum())
        out[f"tilt{th:g}"] = num / den
    out["tilt"] = float(np.mean(list(out.values())))
    return out


def flags(rig: ExtRig, lay: Layout) -> dict:
    spec = lay.spec()
    ang = [min(abs((math.degrees(math.atan2(c.pos[1], c.pos[0])) - math.degrees(math.atan2(y, x)) + 180) % 360 - 180) for x, y in POSTS) for c in rig.cams]
    glare = sum(bool(c.in_view(o.pos, 20.0)) for c in rig.cams for o in rig.cams if o is not c)
    per_bus = int(USB2_ISO // spec.usb_bytes)
    return {"post_deg": float(min(ang)), "glare": glare, "usb_mb_s": spec.usb_bytes / 1e6, "per_bus": per_bus,
            "usb_buses": math.ceil(len(rig.cams) / per_bus) if per_bus else None}


def kinds() -> list[str]:
    """Per scenario: Catch's drops and side throws ('catch'), Return's INCOMING rows ('return')."""
    return ["catch"] * len(THROWS_DROP) + ["return"] * 6 + ["catch"] * len(THROWS_SIDE)


def j_eq(m: dict) -> float:
    """J with Catch's throws and Return's INCOMING rows each worth half of the per-throw terms (L, F100, near, touch); the
    tilt coverage as it is. (The plain J averages the throws: Catch's 9 against Return's 6.)"""
    k = np.array(kinds())
    lead, near, touch = np.array(m["lead_list"]), np.nan_to_num(np.array(m["near_list"], float)), np.array(m["touch_list"])
    half = lambda v: float(0.5 * v[k == "catch"].mean() + 0.5 * v[k == "return"].mean())  # noqa: E731
    parts = {"L": half(np.minimum(lead, CAP) / CAP), "F100": half((lead >= 0.1).astype(float)), "near": half(near),
             "tilt": m["tilt"], "touch": half(1 / (1 + touch / 10))}
    return float(sum(WEIGHTS[x] * parts[x] for x in WEIGHTS))


def evaluate(lay: Layout, belief: ExtRig | None = None, rig: ExtRig | None = None, noise: bool = False) -> dict:
    rig = rig or lay.rig()
    rows = [run(p, rig, BALLS["golf"], pl, noise=noise, seed=0, belief=belief) for p, pl in scenarios()]
    lead = np.array([r["lead"] for r in rows])
    touch = np.array([min(r["touch_xy"], 200.0) for r in rows])
    m = {"L": float(np.minimum(lead, CAP).mean() / CAP), "F100": float((lead >= 0.1).mean()),
         "near": float(np.nanmean([r["seen_near"] for r in rows])), "seen": float(np.mean([r["seen"] for r in rows])),
         "occluded_near": float(np.nanmean([r["occluded_near"] for r in rows])), "touch_mm": float(touch.mean()),
         "touch_err_mm": float(np.mean([min(r["touch_err"], 200.0) for r in rows])), "blind_end_ms": float(np.mean([r["blind_end"] for r in rows])),
         "leads_ms": [round(1e3 * x) for x in lead], "touch_list": touch.tolist(), "near_list": [r["seen_near"] for r in rows],
         "lead_list": lead.tolist()}
    m.update(tilt_coverage(rig))
    m["touch"] = 1 / (1 + m["touch_mm"] / 10)
    m["J"] = float(sum(WEIGHTS[k] * m[k] for k in WEIGHTS))
    m["J_eq"] = j_eq(m)
    return m


def job(lay: Layout) -> dict:
    return {"layout": asdict(lay), "label": lay.label(), **evaluate(lay), **flags(lay.rig(), lay)}


def pareto(rows: list[dict]) -> list[dict]:
    keys = (("L", 1), ("touch_mm", -1), ("near", 1), ("tilt", 1))
    front = []
    for a in rows:
        if not any(all(b[k] * s >= a[k] * s for k, s in keys) and any(b[k] * s > a[k] * s for k, s in keys) for b in rows):
            front.append(a)
    return front


def as_layout(d: dict) -> Layout:
    return Layout(**{**d, "elev": tuple(d["elev"])})


def stage1() -> list[Layout]:
    return [Layout(az0=a, elev=(e,) * 3, roll=r) for a in (0.0, 15.0, 30.0, 45.0, 60.0) for e in (15.0, 30.0, 45.0, 60.0, 75.0, 90.0, 105.0) for r in (0.0, 90.0)]


def stage2(top: list[dict]) -> list[Layout]:
    out = []
    for t in top:
        base = as_layout(t["layout"])
        out += [replace(base, lens=lens, mode=mode, roll=roll) for lens in LENSES for mode in MODES for roll in (0.0, 90.0)]
    return out


def stage3(top: list[dict]) -> list[Layout]:
    out = []
    for t in top:
        b = as_layout(t["layout"])
        out += [replace(b, az0=b.az0 + da) for da in (-7.5, 7.5) if 0 <= b.az0 + da <= 60]
        out += [replace(b, elev=tuple(x + de for x in b.elev)) for de in (-10.0, 10.0)]
        out += [replace(b, height=h, radius=r) for h in (10.0, 30.0, 50.0) for r in (140.0, 150.0, 158.0) if (h, r) != (b.height, b.radius)]
        for combo in itertools.product((b.elev[0] - 30, b.elev[0], b.elev[0] + 30), repeat=3):  # asymmetric: one low, one mid, one high
            if len(set(combo)) > 1 and max(combo) <= 110 and min(combo) >= 5:
                out.append(replace(b, elev=tuple(combo)))
    return out


def sensitivity(lay: Layout, draws: int, pos_mm: float = 10.0, ang_deg: float = 5.0) -> dict:
    """The score when every camera is off by N(0, pos_mm) per axis and N(0, ang_deg) in aim: calibrated (the host knows the
    real mounts) and not (it files rays under the nominal ones: a bias the filter cannot see)."""
    base = lay.rig()
    cal, unc, err = [], [], []
    for k in range(draws):
        bad = base.perturbed(np.random.default_rng([k, 41]), pos_mm, ang_deg)
        cal.append(evaluate(lay, rig=bad)["J"])
        e = evaluate(lay, rig=bad, belief=base, noise=False)
        unc.append(e["J"])
        err.append(e["touch_err_mm"])
    ref = evaluate(lay)
    return {"J": ref["J"], "J_calibrated": float(np.mean(cal)), "J_uncalibrated": float(np.mean(unc)), "touch_err_uncalibrated_mm": float(np.mean(err)),
            "touch_err_nominal_mm": ref["touch_err_mm"]}


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--stages", default="123")
    ap.add_argument("--sens", type=int, default=12)
    ap.add_argument("--top", type=int, default=4)
    ap.add_argument("--reuse", action="store_true", help="skip the search: take the rows of the last layouts.json, redo selection, sensitivity, report")
    a = ap.parse_args()
    OUT.mkdir(parents=True, exist_ok=True)
    rows: list[dict] = json.loads((OUT / "layouts.json").read_text())["rows"] if a.reuse else []
    seen: set = set()
    with ProcessPoolExecutor(int(os.environ.get("SP2_WORKERS", 4))) as ex:
        def go(lays):
            lays = list(dict.fromkeys(x for x in lays if x not in seen))
            seen.update(lays)
            rows.extend(ex.map(job, lays, chunksize=2))
            print(f"{len(rows)} layouts; best {max(r['J'] for r in rows):.3f}", flush=True)
            (OUT / "layouts_partial.json").write_text(json.dumps(rows, default=jsonable))
        for st in "" if a.reuse else a.stages:
            top = sorted(rows, key=lambda r: -r["J"])[:a.top]
            go(stage1() if st == "1" else stage2(top) if st == "2" else stage3(top))
        base = Layout(az0=30.0)  # the preset (aim 300 mm above the center) for the baseline
        ref = {"label": "preset ext3 (aim 300 mm over the center)", **evaluate(base, rig=rim(EXT3)), **flags(rim(EXT3), base)}
        fixed = evaluate(base, rig=ring(plate(Z_CATCH)[1] + [0, 0, PLATE_TOP], EXT3))
        best = list({r["label"]: r for r in sorted(rows, key=lambda r: -r["J"])[::-1]}.values())[::-1]  # one row per layout, best first
        feasible = [r for r in best if r["post_deg"] >= 15 - 1e-6 and r["usb_buses"] is not None]
        picks = {nm: job(Layout.of(nm)) for nm in RIM_PRESETS}  # the presets, evaluated as the study scores layouts
        chosen = [("search #1", feasible[0]), ("search best, equal elevations", next(r for r in feasible if len(set(r["layout"]["elev"])) == 1)),
                  ("search best, listed mode", next(r for r in feasible if r["layout"]["mode"] == "1280x960@120"))]
        chosen += [(f"preset {nm}", r) for nm, r in picks.items()]
        sens = list(ex.map(sensitivity, [as_layout(r["layout"]) for _, r in chosen], [a.sens] * len(chosen)))
    front = pareto(feasible)
    (OUT / "layouts.json").write_text(json.dumps({"rows": rows, "ref": ref, "fixed_ring": fixed, "chosen": chosen, "sens": sens,
                                                  "pareto": [r["label"] for r in front]}, indent=1, default=jsonable))
    md = ["| what | layout | J | lead L | F100 | near | tilt | touch σ mm | USB buses | post° | glare |", "|---|---|---|---|---|---|---|---|---|---|---|"]
    for what, r in [("preset ext3", ref)] + chosen:
        md.append(f"| {what} | {r['label']} | {r['J']:.3f} | {r['L']:.2f} | {r['F100']:.2f} | {r['near']:.2f} | {r['tilt']:.2f} | {r['touch_mm']:.1f} | {r['usb_buses']} | {r['post_deg']:.0f} | {r['glare']} |")
    md += ["", f"fixed ring (700 mm out, 500 up): J {fixed['J']:.3f} L {fixed['L']:.2f} near {fixed['near']:.2f}", "",
           "| layout | J nominal | J, mounts off ±10 mm ±5° and known | J, off and unknown | touch point error, unknown (mm) |", "|---|---|---|---|---|"]
    md += [f"| {what} | {t['J']:.3f} | {t['J_calibrated']:.3f} | {t['J_uncalibrated']:.3f} | {t['touch_err_uncalibrated_mm']:.0f} (nominal {t['touch_err_nominal_mm']:.0f}) |" for (what, _), t in zip(chosen, sens)]
    md += ["", "Pareto (feasible): " + "; ".join(r["label"] for r in front)]
    (OUT / "layouts.md").write_text("\n".join(md))
    print("\n".join(md))
    from .extcam_plots import layout_figure  # noqa: PLC0415

    layout_figure(feasible, front, [r for _, r in chosen], OUT / "layouts.png")


if __name__ == "__main__":
    main()
