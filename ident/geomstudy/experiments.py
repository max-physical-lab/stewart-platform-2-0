"""The study's heavy experiments (ident/geomstudy): each returns the JSON document it is written as."""

from __future__ import annotations

from pathlib import Path

import numpy as np

from core import procpool
from host.cal import geomfit as GF
from host.cal import geomsolve as ID
from host.cal import geomstore as GS
from host.sense import NotPlaceable
from kin import lash as LA
from kin.lash import crank_ik
from kin.crank import CrankIK

from . import DATA, RECS, SCAN_RECS
from . import data as D
from core.rig import rig_of
from twin.massmodel import mech_model

BOARD = [("board", "lens"), ("board", "camera"), ("board", "map"), ("board", "place")]
VARIANTS = {  # name -> (records, free blocks, widened priors[, start[, ruler sd]]): the models compared (doc §5) and the observability controls (§8);
    # start "anchored": the camera re-fitted to the store's mechanism first (host/cal/geomanchor.py, geomfit's default), else the store's
    "zeros@d": (("geom-1201d",), BOARD + [(ID.MECH, "zero")], {}),
    "legs66@d": (("geom-1201d",), BOARD + [(ID.MECH, "legs")], {}),
    "B@d": (("geom-1201d",), GF.FREE, {}),
    "zeros@all": (RECS, BOARD + [(ID.MECH, "zero")], {}),
    "legs66@all": (RECS, BOARD + [(ID.MECH, "legs")], {}),
    "B-widecam@all": (RECS, GF.FREE, {("board", "camera"): 10.0}),
    "nozero-widecam@all": (RECS, BOARD + [(ID.MECH, "lash")], {("board", "camera"): 10.0}),
    # the ruler (doc §8: the plate gap at home 157 mm, CAD with the store's zeros 156.1, model B's zeros 164.7): which free vision
    # block carries the zeros' common mode? held = its prior's sd x HELD (fx, fy are the lens block's first two entries)
    "B-fixf@all": (RECS, GF.FREE, {("board", "lens"): [1e-3, 1e-3, 1, 1, 1, 1, 1, 1, 1]}),
    "B-fixmap@all": (RECS, GF.FREE, {("board", "map"): 1e-3}),
    "B-fixf-fixmap@all": (RECS, GF.FREE, {("board", "lens"): [1e-3, 1e-3, 1, 1, 1, 1, 1, 1, 1], ("board", "map"): 1e-3}),
    # every one above moves home the same +8.6 mm in z: can the camera alone carry it (zeros and backlash held at the store's)?
    "camonly-widecam@all": (RECS, BOARD, {("board", "camera"): 10.0}),
    # it does (anchor.py, re-fitted on the pose differences: the bundle adjustment above stops at its start, status 2): model B from it
    "B-anchored@all": (RECS, GF.FREE, {}, "anchored"),
    # its zeros still move home (+3.2 mm z against the ruler's 157): the zeros held at the homing's (the ruler's machine), backlash free
    "nozero-anchored@all": (RECS, BOARD + [(ID.MECH, "lash")], {}, "anchored"),
    # main (anchored, the scans' second frame, the ruler at its 1 mm) gives the gap 2.6 mm over the ruler: does the data truly oppose
    # it, or only outweigh it (many stills, one direction the camera cannot see)? The ruler held to 0.2 mm, the held-out cards compared
    "B-ruler0.2@main": (RECS + SCAN_RECS, GF.FREE, {}, "anchored", 0.2),
}
N_BOX, SEED = 300, 0  # the load experiment's poses drawn from the recorder's box, and its seed


def rig():
    return rig_of()


def judge(prob: ID.Problem, values: dict, rows: list[dict], frames: dict | None = None) -> list[dict]:
    """Each row as the camera sees it on the model at `values`: its pose, distance from home, each leg's load (the model's legs),
    the crank error (deg) with and without the backlash term, the camera's own noise on it (deg: J C J^T of the pose's covariance),
    the crank tip's displacement (mm). A row the camera does not place, or a leg does not reach, is kept with its reason. frames: rev ->
    encoder frame (host/cal/geomfit.py frames): a row of another rev is read with its frame's fitted shift."""
    ik = prob.ik(values)
    geo = crank_ik(ik)
    vb = prob.sources["board"]
    out = []
    for r in rows:
        base = {"rec": r["rec"], "tag": r["tag"], "k": r.get("k"), "leg": r.get("leg"), "s": r.get("s"), "scan": r.get("scan")}
        st = GF.still(r, frame=(frames or {}).get(r.get("rev"), 0))
        try:
            pose, C = vb.estimate(st.obs["board"], values["board"])
            q = ik.reach(pose)[0]
            q_geo, ok = geo.reach(pose)
            if not ok.all():
                raise ValueError("a leg does not reach the camera's pose")
            load = LA.load(geo, pose, q_geo)
            J = geo.jacobian(pose)
        except (ValueError, NotPlaceable, np.linalg.LinAlgError) as e:
            out.append({**base, "skip": f"{type(e).__name__}: {e}"})
            continue
        q_enc = ID.q_of(values, st)
        e = q - q_enc
        out.append(
            {
                **base,
                "pose": pose.round(4).tolist(),
                "spread": round(float(GF.spread(pose)), 4),
                "load": load.round(3).tolist(),
                "e_deg": np.degrees(e).round(4).tolist(),
                "e_geo_deg": np.degrees(q_geo - q_enc).round(4).tolist(),
                "sd_vis_deg": np.degrees(np.sqrt(np.clip(np.diag(J @ C @ J.T), 0, None))).round(4).tolist(),
                "tip_mm": (np.abs(e) * geo.c).round(4).tolist(),
            }
        )
    return out


def gauge(prob: ID.Problem, values: dict) -> dict:
    """The zeros' common mode: the fitted camera less the store's (eye mm, turn deg), and the pose the fitted machine stands at when
    its encoders read CAD's IK of home (the plate's move when the fit is applied, mm and deg)."""
    from space.scene import home_pose

    home, ik0 = home_pose(), prob.ik0
    if ik0 is None:
        raise ValueError("gauge: the problem has no mechanism")
    moved = prob.ik(values).forward(ik0.reach(home)[0], guess=home) - home
    return {
        "camera": (np.asarray(values["board"]["camera"]) - np.asarray(prob.values["board"]["camera"])).round(3).tolist(),
        "home_moves": moved.round(3).tolist(),
    }


def _fit(
    recs, free=None, widen=None, max_nfev: int = 300, data: Path = DATA, log=print, start: str | None = None, refs: list[dict] | None = None
) -> tuple[dict, list[dict]]:
    heads, rows, _ = GF.load(D.records(recs, data))
    res = GF.fit(D.store(data), rig(), rows, max_nfev, log, free=free, widen=widen, anchor=start == "anchored", refs=refs)
    f = res["fit"]
    m = f.values[ID.MECH]
    return {
        "recs": list(recs),
        "start": start or "store",
        "anchor": res["anchor"],
        "encoders": [{k: h.get(k) for k in ("rev", "zero", "turns", "seed", "rho")} for h in heads],
        "free": [f"{o}.{b}" for o, b in res["prob"].free],
        "widen": {f"{o}.{b}": np.asarray(k, float).tolist() for (o, b), k in (widen or {}).items()},
        "stills": {"train": res["train"], "test": res["test"]},
        "held_out": res["held"],
        "before": res["before"],
        "region": res["region"],
        "accepted": res["accepted"],
        "why": res["why"],
        "cad": res["cad"],
        "deviation": res["dev"],
        "px_rms": f.px_rms,
        "cost": float(f.cost),
        "nfev": f.nfev,
        "status": f.status,
        "zero_deg": np.degrees(m["zero"]).round(4).tolist(),
        "lash_deg": np.degrees(m["lash"]).round(4).tolist(),
        "frames": res["frames"],
        "gaps": res["gaps"],
        "shift_deg": None if "shift" not in m else np.degrees(m["shift"]).round(4).tolist(),
        "gauge": gauge(res["prob"], f.values),
    }, [res]  # (res: the caller's, not written)


def main(data: Path = DATA, max_nfev: int = 300, log=print) -> dict:
    """Model B as geomfit fits it now: the camera anchored, the four records (rev 88) and the symmetric scans (SCAN_RECS, rev 92: their
    frame's offsets fitted), the user's ruler at home."""
    recs = RECS + SCAN_RECS
    doc, (res,) = _fit(recs, max_nfev=max_nfev, data=data, log=log, start="anchored", refs=[D.ruler(data)])
    f = res["fit"]
    rows = D.rows_of(D.records(recs, data))
    return {
        **doc,
        "band": LA.BAND,
        "half": GF.HALF.tolist(),
        "values": D.values_json(f.values),
        "rows": judge(res["prob"], f.values, rows, GF.frames(D.store(data), rows)),
    }


def variant(name: str, data: Path = DATA, max_nfev: int = 300) -> tuple[str, dict]:
    recs, free, widen, *opt = VARIANTS[name]  # opt: the start ("anchored" or the store's), the ruler's sd (mm; absent: no ruler)
    refs = [{**D.ruler(data), "sd_mm": opt[1]}] if len(opt) > 1 else None
    doc, _ = _fit(recs, free, widen, max_nfev, data, log=lambda s: None, start=opt[0] if opt else None, refs=refs)
    return name, {"name": name, **doc}


def variants(data: Path = DATA, jobs: int = 3, max_nfev: int = 300, log=print, only=None) -> dict:
    """Every VARIANTS fit (`only`: those named), `jobs` at a time; each also written as variants/<name> as it ends."""
    names = [n for n in VARIANTS if only is None or n in only]
    out = {}
    with procpool.pool(jobs) as ex:
        for name, doc in ex.map(variant, names, [data] * len(names), [max_nfev] * len(names)):
            D.write(f"variants/{name}", doc, data)
            log(f"variant {name}: held-out tip p95 {doc['held_out'].get('tip_mm', [None] * 2)[1]} mm, region rho {doc['region']['rho']}")
            out[name] = doc
    return out


def _main_problem(data: Path) -> tuple[ID.Problem, dict]:
    """The main fit's model rebuilt from main.json: its store's board, its fitted values, CAD's legs."""
    vb, _ = GS.board(D.store(data), rig())
    values = D.values_of(D.read("main", data)["values"])
    return ID.Problem({"board": vb}, values, [], CrankIK(rig())), values


def load(data: Path = DATA) -> dict:
    """The statics' load (kin/lash.py, CAD's legs) against the full gravity model (mech/dynamics.py: the plate and the legs, CAD's
    masses): per leg and pose whether the two give the same side, over the main record's camera poses and N_BOX drawn from the
    recorder's box; where they differ, the gravity torque's size there. And the gravity torque's size over the stills."""
    from host.analysis.geomrec import BOX_HI, BOX_LO  # lazy: defers numba/scipy
    from mech.dynamics import Dynamics  # lazy: defers numba
    from space.tracked_platform import Platform  # lazy: defers numba
    from space.scene import load_scene

    s = load_scene(meshes="render")
    mm = mech_model(s.meshes, s.catalog, s.rig)
    dyn, ik0 = Dynamics(Platform(s.rig), mm), CrankIK(rig())
    stills = [np.asarray(r["pose"], float) for r in D.read("main", data)["rows"] if "pose" in r and r["tag"] != "scan"]
    rng = np.random.default_rng(SEED)
    box = [p for p in BOX_LO + (BOX_HI - BOX_LO) * rng.random((N_BOX * 3, 6)) if ik0.reach(p)[1].all()][:N_BOX]

    def compare(poses) -> dict:
        L, G = [], []
        for p in poses:
            try:
                L.append(LA.load(ik0, p))
            except (ValueError, np.linalg.LinAlgError):
                continue
            G.append(dyn.model(p)["g"])
        L, G = np.array(L), np.array(G)
        same = np.sign(L) == np.sign(G)
        k = 1 if same.mean() >= 0.5 else -1  # (the two signs' convention: the holding torque against gravity's)
        agree = same if k == 1 else ~same
        return {
            "poses": len(L),
            "convention": k,
            "agree": round(float(agree.mean()), 4),
            "differ": int((~agree).sum()),
            "differ_g_max_Nm": round(float(np.abs(G[~agree]).max()), 4) if (~agree).any() else 0.0,
            "g_abs_median_Nm": round(float(np.median(np.abs(G))), 4),
            "g_range_Nm": [[round(float(G[:, i].min()), 3), round(float(G[:, i].max()), 3)] for i in range(6)],
        }

    return {
        "stills": compare(stills),
        "box": compare(box),
        "plate_kg": round(float(mm.platform.m), 4),
        "leg_kg": round(float(sum(b.m for b in mm.legs[0])), 4),
        "seed": SEED,
    }


def rep(data: Path = DATA) -> dict:
    """The repeatability record (rev 86): each capture judged on the main fit's model (a constant bias per leg cancels between visits),
    then per pose its visit-to-visit spread (sd, range per leg); `hold` is the camera's own (captures with no move between)."""
    prob, values = _main_problem(data)
    rows, _ = D.captures("rep-1201", "rep.jsonl", "rep_tags.json", data)
    J = [r for r in judge(prob, values, rows) if "skip" not in r]
    out = {}
    for tag in sorted({r["tag"] for r in J}):
        E = np.array([r["e_deg"] for r in J if r["tag"] == tag])
        P = np.array([r["pose"] for r in J if r["tag"] == tag])
        if len(E) >= 2:
            out[tag] = {
                "n": len(E),
                "sd_deg": E.std(0, ddof=1).round(4).tolist(),
                "range_deg": np.ptp(E, 0).round(4).tolist(),
                "pose_sd": P.std(0, ddof=1).round(4).tolist(),
                "mean_deg": E.mean(0).round(3).tolist(),
            }
    return {"captures": len(rows), "judged": len(J), "poses": out}


def pilot(data: Path = DATA, max_nfev: int = 300) -> dict:
    """The pilot (rev 86): the vision model alone (lens and the board's map free, every still's pose free, no mechanism) fitted on the
    train and home stills; each test still's pose then solved alone, before (the store's model) and after: the pixel error."""
    rows, doc = D.captures("pilot-1201", "pilot.jsonl", "tags.json", data)
    vb, p0 = GS.board(doc, rig())
    tr = [GF.still(r) for r in rows if r["tag"] in ("train", "home")]
    te = [GF.still(r) for r in rows if r["tag"] == "test"]

    def held(values) -> dict:
        return ID.solve(ID.Problem({"board": vb}, values, []), te, max_nfev=max_nfev).px_rms

    f = ID.solve(ID.Problem({"board": vb}, {"board": p0}, [("board", "lens"), ("board", "map")]), tr, max_nfev=max_nfev)
    return {
        "train": len(tr),
        "test": len(te),
        "held_px_before": held({"board": p0}),
        "held_px_after": held(f.values),
        "train_px_after": f.px_rms,
        "nfev": f.nfev,
    }
