"""Does the heave's depth limit the steer's tilt? (docs/catching-frontier.md §4, heave depth)

Runs frontier trials (catching/frontier.py draws) with SteerCatch._steer_at recorded: at every aim, the plate's pose at the
contact (x, y from the slide, z from the heave plan in force), the tilt the aim asks (`need`, deg), the cap the shield enforces
there toward any push (`cap`, Shield.cap_any), and the best cap at the same x, y over the plans' z range (`best`, at `z_best`).
A contact is DEPTH-limited when need > cap but the same x, y at some z would allow it (best ≥ need).

    uv run python -m catching.depthscreen run   [--vh 1000 --psi 180 -n 4 -j 4 --seed 0 -o out.json]   (a frontier row, ≈ the §4 tables')
    uv run python -m catching.depthscreen show  out.json …
"""

from __future__ import annotations

import argparse
import json
import math
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path

import numpy as np

from .steer import SteerCatch, T_HOME
from .steeraim import HOLD

TOL = 0.25  # deg: need within this of the cap is not limited by it (the table's resolution)
CLUSTER = 0.02  # s: aims at contacts this close are the same contact (the last call wins)
_PATCHED = [False]


def _record(self, est0, path, cut, tc, u, v_rel, zc, early=False):
    from .coslide import STEP  # noqa: F401  (import cost paid once, outside the timed trial)
    from .machine import z_range
    from .slide import contact_xy

    e, k = self.ball.restitution, self.ball.k
    T = 2 * (u + e * v_rel) / 9810.0
    xs, ys = self._slide_paths()
    p_c = contact_xy(est0, tc) - self.home_xy
    v_l = np.asarray(est0["vel"][:2], float)
    U_in = self._u_in((self.flight.resets, est0["bounces"]))
    if T >= T_HOME:
        v_des = -p_c / T
        v_des *= min(1.0, 300.0 / max(float(np.linalg.norm(v_des)), 1e-9))
        n = (v_des - v_l) / ((1 + e) * v_rel) - self.theta
    elif U_in is not None:
        n = -(1 + k) * U_in / ((1 + e) * v_rel) - self.theta
    else:
        n = -self.theta
    need = math.degrees(math.asin(min(float(np.linalg.norm(n)), 1.0)))
    xy = np.array([xs.at(tc), ys.at(tc)]) if xs is not None and ys is not None else self.base[:2].copy()
    z = float(path.at(tc))
    lo, hi = z_range()
    zs = np.append(np.arange(lo, hi, 2.5), z)
    poses = np.zeros((len(zs), 6))
    poses[:, :2], poses[:, 2] = xy, zs
    caps = self.shield.cap_any(poses)
    th = tc + np.linspace(0.0, HOLD, 5)  # the plate during the tilt's hold (the heave plan in force: it brakes after the contact)
    zh = np.array([path.at(float(x)) for x in th])
    ph = np.zeros((len(th), 6))
    ph[:, :2] = np.array([[xs.at(float(x)), ys.at(float(x))] for x in th]) if xs is not None and ys is not None else self.base[:2]
    ph[:, 2] = zh
    cap_hold, z_hold = float(self.shield.cap_any(ph).min()), float(zh.min())
    before = dict(self.stats["steer_fit"])
    out = type(self)._steer_at_orig(self, est0, path, cut, tc, u, v_rel, zc, early)
    fit = [k_ for k_, v in self.stats["steer_fit"].items() if v != before.get(k_, 0)]
    self._screen.append({"tc": float(tc), "z": z, "d": float(np.hypot(*xy)), "u": float(u), "v_rel": float(v_rel), "need": need,
                         "cap": float(caps[-1]), "best": float(caps.max()), "z_best": float(zs[int(np.argmax(caps))]),
                         "z_need": float(zs[:-1][caps[:-1] >= min(need, 8.0) - TOL].max()) if (caps[:-1] >= min(need, 8.0) - TOL).any() else None,
                         "cap_hold": cap_hold, "z_hold": z_hold,
                         "fit": fit[0] if fit else None, "early": bool(early), "lift_wait": float(self.spec.z_wait)})
    return out


def patch() -> None:
    if not _PATCHED[0]:
        SteerCatch._steer_at_orig = SteerCatch._steer_at  # pyright: ignore[reportAttributeAccessIssue]
        SteerCatch._steer_at = _record  # pyright: ignore[reportAttributeAccessIssue]
        _PATCHED[0] = True


def flatten(zc: float) -> None:
    """The ceiling of what depth could give (NOT certified): home.tilt's rows below the node at zc read as that node's. Before the first
    table read of the process (catching/tiltcap.py _table, Shield: both read this dict)."""
    from .machine import assets

    t = assets()[1]["home"]["tilt"]
    i = max(j for j, z in enumerate(t["z"]) if z <= zc)
    for j in range(i):
        t["cap"][j] = t["cap"][i]


def one(job) -> dict:
    """A frontier trial (catching/frontier.py `trial`) with its aims: contacts the plant made, each with the last aim before it."""
    from . import frontier
    from .compare import cause

    patch()
    if job[1].get("zcap") is not None:
        flatten(float(job[1]["zcap"]))
    box: list = []

    def on_step(p, catch, t0):
        if not box:
            catch._screen = []
            box.append((catch, t0))
    r = frontier.trial(job, on_step)
    catch, t0 = box[0] if box else (None, 0.0)
    aims = sorted(getattr(catch, "_screen", []), key=lambda a: a["tc"])
    merged: list[dict] = []
    for a in aims:
        if merged and a["tc"] - merged[-1]["tc"] < CLUSTER:
            merged[-1] = a
        else:
            merged.append(a)
    touches = [t0 + t["t"] for t in r.get("touch", [])]
    for a in merged:
        j = [i for i, t in enumerate(touches) if abs(t - a["tc"]) < 0.03]
        a["idx"] = j[0] if j else None
    return {"ball": r["ball"], "h": r["h"], "r": r["r"], "phi": r["phi"], "i": r["i"], "seed": r["seed"], "lost": r["lost"],
            "cause": cause(r), "touch_r": [t["r"] for t in r.get("touch", [])], "counts": r.get("counts"), "aims": merged, "rpm_max": r.get("rpm_max")}


def classify(t: dict) -> str | None:
    """For a lost trial: the first of its first three contacts whose aim was depth-limited, else None."""
    for a in t["aims"]:
        if a["idx"] is not None and a["idx"] < 3 and a["need"] > a["cap"] + TOL and a["best"] >= min(a["need"], 8.0) - TOL:
            return "depth"
    return None


def show(paths: list[Path]) -> None:
    ts = [t for p in paths for t in json.loads(p.read_text())["trials"]]
    lost = [t for t in ts if t["lost"]]
    print(f"{len(ts)} trials, {len(lost)} lost: " + ", ".join(f"{c} {sum(t['cause'] == c for t in lost)}" for c in sorted({t['cause'] for t in lost})))
    aims = [(t, a) for t in ts for a in t["aims"] if a["idx"] is not None and a["idx"] < 3]
    lim = [(t, a) for t, a in aims if a["need"] > a["cap"] + TOL]
    dep = [(t, a) for t, a in lim if a["best"] >= min(a["need"], 8.0) - TOL]
    print(f"aimed contacts (first 3): {len(aims)}; tilt-limited (need > cap): {len(lim)}; depth-limited (a better z at the same x, y allows it): {len(dep)}")
    print(f"  of those, plate z at the contact: median {np.median([a['z'] for _, a in dep]):.1f} mm, z needed (deepest allowing it) "
          f"median {np.median([a['z_need'] for _, a in dep if a['z_need'] is not None]):.1f}; need median {np.median([a['need'] for _, a in dep]):.1f} deg, "
          f"cap median {np.median([a['cap'] for _, a in dep]):.1f}, best {np.median([a['best'] for _, a in dep]):.1f}")
    print(f"trials with a depth-limited contact: {len({id(t) for t, _ in dep})}; of them lost: {len({id(t) for t, _ in dep if t['lost']})}; "
          f"lost off the plate with one: {sum(1 for t in lost if t['cause'] == 'off the plate' and classify(t))} of {sum(t['cause'] == 'off the plate' for t in lost)}")
    for lo, hi in ((-20, -10), (-10, -5), (-5, 0), (0, 5), (5, 10), (10, 20), (20, 100)):
        sel = [(t, a) for t, a in aims if lo <= a["z"] < hi]
        if sel:
            print(f"  z in [{lo}, {hi}): {len(sel):4d} contacts, mean cap {np.mean([a['cap'] for _, a in sel]):.1f}, mean need {np.mean([a['need'] for _, a in sel]):.1f}, "
                  f"limited {sum(a['need'] > a['cap'] + TOL for _, a in sel)}, depth {sum(a['need'] > a['cap'] + TOL and a['best'] >= min(a['need'], 8) - TOL for _, a in sel)}")
    print("first-contact z by index:")
    for k in range(3):
        zs = [a["z"] for t, a in aims if a["idx"] == k]
        if zs:
            print(f"  contact {k}: n {len(zs)}, z median {np.median(zs):.1f} [p10 {np.percentile(zs, 10):.1f}, p90 {np.percentile(zs, 90):.1f}]")


def main() -> None:
    ap = argparse.ArgumentParser(description=(__doc__ or "").splitlines()[0])
    sub = ap.add_subparsers(dest="cmd", required=True)
    r = sub.add_parser("run")
    r.add_argument("--vh", type=float, default=1000.0)
    r.add_argument("--psi", type=float, default=180.0)
    r.add_argument("-n", type=int, default=2)
    r.add_argument("--seed", type=int, default=0)
    r.add_argument("-j", type=int, default=2)
    r.add_argument("--spec", default="")
    r.add_argument("--zcap", type=float, default=None, help="the ceiling run: the tilt table below this z read as its row at it (not certified)")
    r.add_argument("--idx", default="", help="only these positions (comma-separated) of the grid's trials")
    r.add_argument("--limit", type=int, default=0, help="the first N trials only")
    r.add_argument("-o", type=Path, required=True)
    s = sub.add_parser("show")
    s.add_argument("paths", type=Path, nargs="+")
    a = ap.parse_args()
    if a.cmd == "show":
        return show(a.paths)
    from . import frontier

    spec = {k: float(v) for k, v in (p.split("=") for p in a.spec.split(",") if p)}
    over = {"hold": 0.0, "planner": "tick", **({"vh": a.vh, "psi": a.psi} if a.vh else {}), **({"spec": spec} if spec else {}),
            **({"zcap": a.zcap} if a.zcap is not None else {})}
    todo = [{**c, "level": [0.0577 * x for x in c["level"]], **over}
            for c in frontier.jobs(["golf", "pingpong"], [100.0, 300.0, 1000.0, 2000.0], [0.0, 40.0, 80.0, 120.0], [0.0, 30.0], a.n, a.seed)]
    todo = [todo[int(i)] for i in a.idx.split(",")] if a.idx else todo[:a.limit] if a.limit else todo
    with ProcessPoolExecutor(a.j) as ex:
        trials = list(ex.map(one, [("default", c) for c in todo], chunksize=1))
    a.o.parent.mkdir(parents=True, exist_ok=True)
    a.o.write_text(json.dumps({"trials": trials}))
    print(f"-> {a.o}")


if __name__ == "__main__":
    main()
