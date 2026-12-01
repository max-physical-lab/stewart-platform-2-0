"""The geometric identification's fit (plan S4): host/cal/geomrec.py's stills -> the vision blocks (lens, camera, map, place) and the
mechanism's 66 (host/cal/geomsolve.py), judged on the stills it never saw.

    train   the stills tagged train and home: every block free, from the store's values (host/cal/geomstore.py board, legs)
    test    the stills tagged test: each one's pose from the camera alone (the fitted vision model), through the fitted legs' IK, less
            what the encoders read = the crank error a consumer of the model would see (Follow, the skip watch): its median, p95, max
    accept  ACCEPT's held-out bounds and PLAUSIBLE's bounds on the legs' deviations from CAD (a fit that bends the geometry past what
            machining allows to buy pixels is not taken)

The store is written (actor ident:geom, host/cal/geomstore.py sections) only when the fit is accepted and every record has ended (its
link.json): a fit of a record still going on (the data is live: analyse it as it comes) reports and leaves fit.json in the last record's
directory, nothing else.

    uv run python -m host.cal.geomfit geom <record dir> [<record dir> ...] [--no-write]
    (calrun.fit geom NAME[,NAME]: the same, as a job of the hub: host/cal/caljobs.py)"""

from __future__ import annotations

import argparse
import json
import time
from pathlib import Path

import numpy as np

from host.cal import geomstore as GS
from host.cal import geomsolve as ID
from kin import mech as MK

ACCEPT = {"median_deg": 0.05, "max_deg": 0.15}  # the held-out crank error (plan S4)
PLAUSIBLE = {"pivot_mm": 2.0, "axis_deg": 1.0, "length_mm": 1.0, "upper_mm": 2.0}  # |deviation| from CAD (plan S4)
MIN_CORNERS = 20  # a still with fewer corners is not used
SD_PX = 0.3  # the model's pixel sigma (host/sense/board.py BoardObs)
FREE = [("board", "lens"), ("board", "camera"), ("board", "map"), ("board", "place"), (ID.MECH, "legs")]


def progress(stage: str, f: float) -> None:
    print(f"PROGRESS {stage} {f:.2f}", flush=True)  # (host/cal/caljobs.py reads these)


def load(dirs: list[Path]) -> tuple[list[dict], list[dict], bool]:
    """(headers, rows, ended): every record's stills.jsonl; ended: each has its link.json (the record is over)."""
    heads, rows = [], []
    for d in dirs:
        text = (d / "stills.jsonl").read_text()
        lines = text.splitlines() if text.endswith("\n") else text.splitlines()[:-1]  # (a line being written is not read yet)
        for line in lines:
            r = json.loads(line)
            (heads if "header" in r else rows).append(r["header"] if "header" in r else {**r, "rec": d.name})
    return heads, rows, all((d / "link.json").exists() for d in dirs)


def still(r: dict, sd_px: float = SD_PX):
    from host.sense.board import BoardObs

    return ID.Still({"board": BoardObs(np.asarray(r["ids"], int), np.asarray(r["px"], float).reshape(-1, 2), sd_px)}, np.asarray(r["q"], float))


def crank_errors(prob: ID.Problem, values: dict, stills: list) -> np.ndarray:
    """(n, 6) deg: the camera-implied crank angle less the encoders' (host/cal/geomsolve.py camera_cranks)."""
    return np.array([np.degrees(ID.camera_cranks(prob, values, "board", s.obs["board"]) - s.q) for s in stills]).reshape(-1, 6)


def stats(e: np.ndarray) -> dict:
    if not e.size:
        return {"n": 0}
    a = np.abs(e)
    return {"n": int(len(e)), "median_deg": round(float(np.median(a)), 4), "p95_deg": round(float(np.percentile(a, 95)), 4),
            "max_deg": round(float(a.max()), 4), "rms_deg": round(float(np.sqrt(np.mean(e ** 2))), 4),
            "leg_rms_deg": np.sqrt(np.mean(e ** 2, 0)).round(4).tolist()}


def deviations(d) -> dict:
    """The largest |deviation| from CAD of each kind (mm, deg), over the six legs."""
    d = np.asarray(d, float).reshape(6, MK.NL)
    return {"pivot_mm": round(float(np.abs(d[:, 0:3]).max()), 3), "axis_deg": round(float(np.degrees(np.abs(d[:, 3:5]).max())), 3),
            "length_mm": round(float(np.abs(d[:, 6:8]).max()), 3), "upper_mm": round(float(np.abs(d[:, 8:11]).max()), 3),
            "zero_deg": np.degrees(d[:, 5]).round(3).tolist()}


def cad_dev(ik0, ik, poses) -> dict:
    """How far the identified machine's joints stand from CAD's with the plate at the same pose (mm): each leg's pivot, crank tip and
    plate joint, the largest over `poses` (plan S6's safety check). The motion space is certified on CAD's meshes with the operational
    error ball (space/error.py ERR, e mm of part motion): a machine whose joints sit farther than e from CAD's is outside what that
    certificate covers (`recertify`), whichever IK the host drives it with."""
    from space.error import ERR
    from space.kin import pose_T

    def joints(k, p):
        q, ok = k.reach(p)
        tip = k.pivot + k.c[:, None] * (np.cos(q)[:, None] * k.e1 + np.sin(q)[:, None] * k.e2)
        R, t = pose_T(p, k.center)
        up = k.upper @ R.T + t
        return np.stack([np.broadcast_to(k.pivot, tip.shape), tip, up]), ok

    worst, unreached = np.zeros(6), 0
    for p in np.asarray(poses, float):
        (a, oka), (b, okb) = joints(ik0, p), joints(ik, p)
        if not (oka.all() and okb.all()):  # a pose the machine stood at that a leg (CAD's or the identified) does not reach: not measured
            unreached += 1
            continue
        worst = np.maximum(worst, np.linalg.norm(a - b, axis=2).max(0))
    mx = float(worst.max())
    return {"max_mm": round(mx, 3), "leg_max_mm": worst.round(3).tolist(), "ball_mm": float(ERR["e"]), "poses": len(poses),
            "unreached": unreached, "recertify": bool(mx > ERR["e"] or unreached > 0)}  # (unreached: no claim either way, so no pass)


def verdict(held: dict, dev: dict) -> tuple[bool, list[str]]:
    """(accepted, why not). A bound holds only for a finite value at or under it (NaN: a leg that does not reach, is not accepted)."""
    def within(x, v) -> bool:
        return bool(np.isfinite(x) and x <= v)

    if held.get("n", 0) == 0:
        why = ["no held-out stills"]
    else:
        why = [f"held-out {k} {held[k]} > {v}" for k, v in ACCEPT.items() if not within(held[k], v)]
    why += [f"{k} {dev[k]} > {v}" for k, v in PLAUSIBLE.items() if not within(dev[k], v)]
    return not why, why


def fit(doc: dict, rig: dict, rows: list[dict], max_nfev: int = 300, log=print) -> dict:
    """The fit of `rows` on the store `doc`'s start: {prob, fit, train, test, held, before, dev, accepted, why}."""
    from kin.crank import CrankIK

    vb, p0 = GS.board(doc, rig)
    rows = [r for r in rows if len(r["ids"]) >= MIN_CORNERS]
    tr = [still(r) for r in rows if r["tag"] in ("train", "home")]
    te = [still(r) for r in rows if r["tag"] == "test"]
    if len(tr) < 12:
        raise ValueError(f"geomfit: {len(tr)} train stills (want at least 12)")
    prob = ID.Problem({"board": vb}, {"board": p0, ID.MECH: {"legs": GS.legs(doc)}}, FREE, CrankIK(rig))
    before = stats(crank_errors(prob, prob.values, te))
    log(f"geomfit: {len(tr)} train, {len(te)} test stills; held-out before: {before}")
    f = ID.solve(prob, tr, max_nfev=max_nfev, ftol=1e-5, log=log)
    held, dev = stats(crank_errors(prob, f.values, te)), deviations(f.values[ID.MECH]["legs"])
    ok, why = verdict(held, dev)
    cad = cad_dev(prob.ik0, prob.ik(f.values), f.poses)
    return {"prob": prob, "fit": f, "vb": vb, "train": len(tr), "test": len(te), "held": held, "before": before, "dev": dev,
            "cad": cad, "accepted": ok, "why": why}


def report(res: dict, heads: list[dict], dirs: list[Path]) -> dict:
    from source import provenance

    f = res["fit"]
    return {"recs": [d.name for d in dirs], "stills": {"train": res["train"], "test": res["test"]}, "held_out": res["held"],
            "held_out_before": res["before"], "deviation": res["dev"], "cad": res["cad"], "px_rms": f.px_rms,
            "train_crank_rms_deg": None if f.crank_deg is None else round(float(np.sqrt(np.nanmean(f.crank_deg ** 2))), 4),
            "nfev": f.nfev, "status": f.status, "accepted": res["accepted"], "why": res["why"],
            "encoders": [{k: h.get(k) for k in ("rev", "zero", "turns")} for h in heads], "code": provenance.commit(),
            "at": time.strftime("%Y-%m-%dT%H:%M:%S")}


def main() -> None:
    ap = argparse.ArgumentParser(description=(__doc__ or "").split("\n\n")[0])
    ap.add_argument("step", choices=("geom",))
    ap.add_argument("dirs", nargs="+", type=Path)
    ap.add_argument("--no-write", action="store_true", help="report only, even when every record has ended")
    ap.add_argument("--max-nfev", type=int, default=300)
    a = ap.parse_args()
    from core.paths import calibration_path
    from host.cal.calstore import CalStore
    from host.served.realtwin import rig_of

    progress("load", 0.0)
    heads, rows, ended = load(a.dirs)
    store = CalStore(Path(calibration_path()))
    doc = store.read()
    progress("fit", 0.1)
    res = fit(doc, rig_of(), rows, a.max_nfev, log=lambda s: print(s, flush=True))
    progress("judge", 0.9)
    rep = report(res, heads, a.dirs)
    f = res["fit"]
    secs = GS.sections(res["vb"], f.values["board"], f.values[ID.MECH]["legs"], rep)
    (a.dirs[-1] / "fit.json").write_text(json.dumps({**secs, "poses": f.poses.round(4).tolist()}, indent=1))
    wrote = None
    if ended and rep["accepted"] and not a.no_write:  # (a fit not accepted never replaces the sections a consumer reads)
        wrote = GS.write(store, secs, f"geometric identification {','.join(d.name for d in a.dirs)}: "
                                      f"held-out median {rep['held_out'].get('median_deg')} deg, accepted {rep['accepted']}").get("rev")
    print(json.dumps({"held_out": rep["held_out"], "before": rep["held_out_before"], "deviation": rep["deviation"], "cad": rep["cad"],
                      "px_rms": rep["px_rms"], "accepted": rep["accepted"], "why": rep["why"], "ended": ended, "rev": wrote}), flush=True)
    progress("done", 1.0)


if __name__ == "__main__":
    main()
