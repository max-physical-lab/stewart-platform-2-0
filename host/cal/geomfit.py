"""The geometric identification's fit: host/analysis/geomrec.py's stills -> the vision blocks (lens, camera, map, place) and the
mechanism as CAD's legs with each crank's zero and each drive's backlash (host/cal/geomsolve.py zero, lash; kin/lash.py), judged on
the stills it never saw. The legs' 66 geometric deviations stay at the store's (CAD's): fitted free (12-01, geom-1201d), they moved the
joints 12-19 mm off CAD to absorb the backlash, a machine no part could make, outside the motion space's certificate.

    train   the stills tagged train and home: the free blocks (FREE) from the store's values (host/cal/geomstore.py board, legs, lash)
    test    the stills tagged test: each one's pose from the camera alone (the fitted vision model), through the fitted legs' IK, less
            what the encoders read = the crank error a consumer of the model would see (Follow, the skip watch); as the crank tip's
            displacement (mm) and the plate pose error it makes (mm, deg): the scorecard (`budget`)
    region  the poses within rho of home (a share of the recorder's box, `spread`) clear of every load's side change: a scorecard per
            rho (`region`; a record with --rho has stills at every distance up to it, the full box's has almost none near home)
    accept  a region whose held-out crank tip p95 is within the operational error ball (space/error.py ERR e: the motion space is
            certified for parts that far off), and each backlash within LASH_MAX and seen from both sides. The model is the host's
            everywhere; outside the region its error is the full card's, which Vision Follow corrects (12-01: accepted by region)
    frames  each record's encoders read in the frame of the store's rev it was taken at (its header): the start store's rev is frame 0,
            every other rev gets its six offsets fitted (geomsolve `shift`: a rezero's relabelling is not in the files); the camera's
            anchor uses frame 0's stills only
    ruler   a plate gap measured at home (`refs`, host/sense/ruler.py): one more still, placed by the encoders (the mean of its frame's
            home stills), whose gap the fit must give within GAP_TOL; it pins the zeros' common mode in z, which the camera cannot see

The store is written (actor ident:geom, host/cal/geomstore.py sections) only when the fit is accepted and every record has ended (its
link JSON): a fit of a record still going on (the data is live: analyse it as it comes) reports and leaves fit JSON in the last record's
directory, nothing else.

    uv run python -m host.cal.geomfit geom <record dir> [<record dir> ...] [--gap MM[@REV]] [--no-write]
    (calrun.fit geom NAME[,NAME]: the same, as a job of the hub: host/calrun/caljobs.py)"""

from __future__ import annotations

import argparse
import json
import time
from pathlib import Path

import numpy as np

from host.cal import geomstore as GS

from host.emu import geomread
from host.cal import geomsolve as ID
from host.cal.geomsolve import BOX_HI, BOX_LO
from kin import mech as MK
from kin.lash import crank_ik
from core.paths import ASSETS
from core.paths import calibration_path
from core.rig import rig_of
from host.cal.calstore import CalStore
from host.cal.geomanchor import refit
from source import provenance

LASH_MAX = 5.0  # deg: a drive's backlash past this is a broken drive, not one to compensate (measured 0.7-2.3, 12-01)
LASH_SEEN_MIN = 2  # train stills with a leg's load on its other side than at home: fewer, its backlash is the prior's, not measured
MIN_CORNERS = 20  # a still with fewer corners is not used
SD_PX = 0.3  # the model's pixel sigma (host/sense/board.py BoardObs)
HALF = (BOX_HI - BOX_LO) / 2  # the recorder's box's half widths (mm, deg): a region's unit
REGION_RHO = (0.25, 0.5, 0.75, 1.0)  # the regions judged: home ± rho of HALF
REGION_LOAD = 6.0  # a leg's |load| (kin/lash.py) the region keeps clear of: the scan's side changes within ~5 (geomrec's CLEAR_LOAD 4 is on
#                    the host's pose; the camera's is a few mm off it)
REGION_MIN_N = 6  # held-out stills a region's card needs
GAP_TOL = 1.5  # mm: the fitted home's plate gap within this of the ruler's (space/error.py ERR e: the error the space is certified for)
FREE = [("board", "lens"), ("board", "camera"), ("board", "map"), ("board", "place"), (ID.MECH, "zero"), (ID.MECH, "lash")]


def progress(stage: str, f: float) -> None:
    print(f"PROGRESS {stage} {f:.2f}", flush=True)  # (host/calrun/caljobs.py reads these)


def load(dirs: list[Path]) -> tuple[list[dict], list[dict], bool]:
    """(headers, rows, ended): every record's stills.jsonl; ended: each has its link JSON (the record is over)."""
    heads, rows = [], []
    for d in dirs:
        text = (d / "stills.jsonl").read_text()
        lines = text.splitlines() if text.endswith("\n") else text.splitlines()[:-1]  # (a line being written is not read yet)
        rev = enc = None
        for line in lines:
            r = json.loads(line)
            if "header" in r:
                heads.append(r["header"])
                rev = r["header"].get("rev")  # (the store's rev the rows that follow were read at, and `enc`: what read their encoders)
                enc = encoder_frame(r["header"])
            else:
                rows.append({**r, "rec": d.name, "rev": rev, "enc": enc})
    return heads, rows, all((d / "link.json").exists() for d in dirs)


def record_target(heads: list[dict]):
    """The board the records saw (geomrec's header `target`), None: no header names one (the store's is assumed). Records of two boards
    cannot be one fit."""
    from vision.target import Target  # lazy: defers cv2

    ts = {json.dumps(h["target"], sort_keys=True) for h in heads if h.get("target")}
    if len(ts) > 1:
        raise ValueError(f"geomfit: the records saw {len(ts)} different boards: fit each board's records apart")
    return Target(**json.loads(ts.pop())) if ts else None


def still(r: dict, sd_px: float = SD_PX, frame: int = 0):
    from host.sense.board import BoardObs  # lazy: defers cv2/numba

    return ID.Still({"board": BoardObs(np.asarray(r["ids"], int), np.asarray(r["px"], float).reshape(-1, 2), sd_px)}, np.asarray(r["q"], float), frame=frame)


def encoder_frame(d: dict) -> tuple | None:
    """What turns an encoder into a crank angle in `d` (the store, a record's header): its zero and whole turns. None: `d` names neither."""
    zero, turns = d.get("zero"), d.get("turns")
    return None if zero is None or turns is None else (tuple(zero), tuple(turns))


def frames(doc: dict, rows: list[dict]) -> dict:
    """rev -> encoder frame. A frame is the zero and turns (encoder_frame), not the file's rev: a write that leaves both (the zeros marker, a
    lens) moves the rev alone. The store's (and rows without a rev) 0, every other one 1, 2, ... in its revs' order. Rows whose header names
    no zero and turns are told by their rev."""
    base = encoder_frame(doc)
    keys: list[tuple | int | None] = [base]
    out = {doc.get("rev"): 0, None: 0}
    for r in sorted((r for r in rows if r.get("rev") is not None), key=lambda r: r["rev"]):
        rv = int(r["rev"])
        if rv in out:
            continue
        key = r.get("enc") or rv
        if key not in keys:
            keys.append(key)
        out[rv] = keys.index(key)
    return out


def ruler_still(rig: dict, center, ref: dict, rows: list[dict], fr: dict):
    """The ruler's still (host/sense/ruler.py): its gap, placed by the encoders' mean over its frame's home stills (the pose it was
    measured at: the record's home, approached the same way)."""
    from host.sense.ruler import GapObs, PlateGap  # lazy: defers numba

    f = fr.get(ref.get("rev"))
    home = [r["q"] for r in rows if r["tag"] == "home" and fr.get(r.get("rev")) == f]
    if f is None or not home:
        raise ValueError(f"geomfit: the ruler's rev {ref.get('rev')} has no home stills in the records (frames {fr})")
    src = PlateGap.of_assets(ASSETS, center)
    return src, ID.Still({"ruler": GapObs(float(ref["gap_mm"]), float(ref.get("sd_mm", 1.0)))}, np.mean(np.asarray(home, float), 0), frame=f)


def views(prob: ID.Problem, values: dict, stills: list) -> dict:
    """Per still of `stills`: its pose from the camera alone (mm, deg), its crank error (deg, 6: that pose through the fitted IK less what
    the encoders read), the crank tip's displacement it is (mm, 6: the error ball's quantity, space/error.py), and the plate pose error it
    makes (the encoders' pose less the camera's: J^-1 e, mm and deg)."""
    ik = prob.ik(values)
    out: dict[str, list] = {"pose": [], "crank_deg": [], "tip_mm": [], "plate_mm": [], "plate_deg": []}
    for s in stills:
        q, pose = ID.camera_view(prob, values, "board", s.obs["board"])
        e = q - ID.q_of(values, s)
        dx = np.linalg.solve(ik.jacobian(pose), e)
        for k, v in (
            ("pose", pose),
            ("crank_deg", np.degrees(e)),
            ("tip_mm", np.abs(e) * crank_ik(ik).c),
            ("plate_mm", np.linalg.norm(dx[:3])),
            ("plate_deg", np.linalg.norm(dx[3:])),
        ):
            out[k].append(np.atleast_1d(v))
    return {k: np.array(v, float) if v else np.zeros((0, 1)) for k, v in out.items()}


def budget(v: dict, keep=None) -> dict:
    """The scorecard of the views `v` (`views`; `keep`: a mask of the stills taken): each quantity's p50 / p95 / max (over legs and
    stills), per leg the rms crank error."""
    keep = np.ones(len(v["pose"]), bool) if keep is None else np.asarray(keep, bool)
    if not keep.any():
        return {"n": 0}

    def pct(a) -> list[float]:
        a = np.abs(a[keep])
        return [round(float(np.median(a)), 4), round(float(np.percentile(a, 95)), 4), round(float(a.max()), 4)]

    return {
        "n": int(keep.sum()),
        **{k: pct(v[k]) for k in ("crank_deg", "tip_mm", "plate_mm", "plate_deg")},
        "leg_rms_deg": np.sqrt(np.mean(v["crank_deg"][keep] ** 2, 0)).round(4).tolist(),
    }


def spread(poses) -> np.ndarray:
    """Each pose's distance from home as a share of the recorder's box (host/analysis/geomrec.py BOX: its half widths, the largest axis)."""
    from space.scene import home_pose

    return np.abs((np.asarray(poses, float) - home_pose()) / HALF).max(-1)


def region(ik0, v: dict) -> dict:
    """The region where the model's error is within the error ball (space/error.py ERR e), from the held-out views `v` (`views`): the
    poses within rho of home (`spread`) with every leg's load (kin/lash.py, CAD's legs) at least REGION_LOAD from its side's change.
    {half, load_min, cards: rho -> scorecard, rho: the largest whose crank tip p95 is within the ball on at least REGION_MIN_N stills
    (None: no region)}. Outside it, the model is what it is: Vision Follow corrects there (host/served, the live camera)."""
    from kin.lash import load  # lazy: defers numba
    from space.error import ERR  # lazy: defers numba

    def clear(p) -> bool:
        try:
            return bool(np.abs(load(ik0, p)).min() >= REGION_LOAD)
        except (ValueError, np.linalg.LinAlgError):  # (a camera pose a leg of CAD does not reach: no load told)
            return False

    d = spread(v["pose"])
    ok = np.array([clear(p) for p in v["pose"]], bool)
    cards, best = {}, None
    for rho in REGION_RHO:
        c = cards[str(rho)] = budget(v, ok & (d <= rho))
        if c["n"] >= REGION_MIN_N and np.isfinite(c["tip_mm"][1]) and c["tip_mm"][1] <= ERR["e"]:
            best = rho
    return {"half": HALF.tolist(), "load_min": REGION_LOAD, "cards": cards, "rho": best}


def deviations(d) -> dict:
    """The largest |deviation| from CAD of each kind (mm, deg), over the six legs."""
    d = np.asarray(d, float).reshape(6, MK.NL)
    return {
        "pivot_mm": round(float(np.abs(d[:, 0:3]).max()), 3),
        "axis_deg": round(float(np.degrees(np.abs(d[:, 3:5]).max())), 3),
        "length_mm": round(float(np.abs(d[:, 6:8]).max()), 3),
        "upper_mm": round(float(np.abs(d[:, 8:11]).max()), 3),
        "zero_deg": np.degrees(d[:, 5]).round(3).tolist(),
    }


def cad_dev(ik0, ik, poses) -> dict:
    """How far the identified machine's joints stand from CAD's with the plate at the same pose (mm): each leg's pivot, crank tip and
    plate joint, the largest over `poses` (the safety check). The motion space is certified on CAD's meshes with the operational
    error ball (space/error.py ERR, e mm of part motion): a machine whose joints sit farther than e from CAD's is outside what that
    certificate covers (`recertify`), whichever IK the host drives it with."""
    from space.error import ERR  # lazy: defers numba
    from space.legkin import pose_T  # lazy: defers numba

    def joints(k, p):
        k = crank_ik(k)  # (the legs' geometry: a backlash moves no joint, kin/lash.py)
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
    return {
        "max_mm": round(mx, 3),
        "leg_max_mm": worst.round(3).tolist(),
        "ball_mm": float(ERR["e"]),
        "poses": len(poses),
        "unreached": unreached,
        "recertify": bool(mx > ERR["e"] or unreached > 0),
    }  # (unreached: no claim either way, so no pass)


def lash_seen(ik0, poses) -> tuple[list[int], int]:
    """(per leg, how many of `poses` have its load on the other side than at home (kin/lash.py load, CAD's legs); how many poses have no
    load told: a fitted pose is the camera's, a few mm off the host's, and one at the box's edge may leave CAD's reach: not counted)."""
    from kin.lash import load  # lazy: defers numba
    from space.scene import home_pose

    s0, n, untold = np.sign(load(ik0, home_pose())), np.zeros(6, int), 0
    for p in np.asarray(poses, float):
        try:
            n += np.sign(load(ik0, p)) != s0
        except (ValueError, np.linalg.LinAlgError):
            untold += 1
    return n.tolist(), untold


def verdict(card: dict, lash_deg, reg: dict, gaps: list | None = None) -> tuple[bool, list[str]]:
    """(accepted, why not): a region (`region`) where the held-out crank tip's p95 is within the error ball (space/error.py ERR e), each
    backlash within [0, LASH_MAX] (a dead band's width) and seen from both sides (card lash_seen, LASH_SEEN_MIN). A bound holds only for a finite value at or under
    it (NaN: a leg that does not reach, is not accepted)."""
    from space.error import ERR  # lazy: defers numba

    def within(x, v) -> bool:
        return bool(np.isfinite(x) and x <= v)

    why = (
        ["no held-out stills"]
        if card.get("n", 0) == 0
        else []
        if reg.get("rho") is not None
        else [
            f"no region of {list(reg['cards'])} has its held-out crank tip p95 within {ERR['e']} mm (space/error.py ERR e) on "
            f"{REGION_MIN_N} stills: " + "; ".join(f"{r}: n {c['n']}" + (f" p95 {c['tip_mm'][1]}" if c["n"] else "") for r, c in reg["cards"].items())
        ]
    )
    why += [f"leg {i} backlash {b:.2f} deg not within [0, {LASH_MAX}]" for i, b in enumerate(lash_deg) if not (within(b, LASH_MAX) and b >= 0)]
    why += [
        f"leg {i} backlash seen in {n} train stills with its load reversed (< {LASH_SEEN_MIN}): not measured"
        for i, n in enumerate(card["lash_seen"])
        if n < LASH_SEEN_MIN
    ]
    why += [
        f"the fitted plate gap {g['fit']} mm is {g['fit'] - g['ruler']:+.2f} from the ruler's {g['ruler']} (> {GAP_TOL})"
        for g in gaps or []
        if not abs(g["fit"] - g["ruler"]) <= GAP_TOL
    ]
    return not why, why


def seed_new_board(doc: dict, rig: dict, vb, p0: dict, rows: list[dict], fr: dict, target, log=print) -> dict | None:
    """When the records saw another board than the store's: its place (into p0) from the home stills in the store's frame, their plate
    poses by CAD's FK of the encoders (GS.seed_place). -> what was seeded, None: the store's own board."""
    from host.cal.boardstore import same_board  # lazy: defers cv2
    from kin.crank import CrankIK  # lazy: defers numba

    if target is None or same_board(target, GS.target_of(doc)):
        return None
    home = [r for r in rows if r["tag"] == "home" and not fr[r.get("rev")]] or [r for r in rows if not fr[r.get("rev")]][:8]
    if not home:
        raise ValueError("geomfit: a new board and no still in the store's frame to place it from")
    ik_cad = CrankIK(rig)
    poses = [ik_cad.forward(np.asarray(r["q"], float)) for r in home]
    p0["place"], rms = GS.seed_place(vb, p0, poses, [(np.asarray(r["ids"], int), np.asarray(r["px"], float).reshape(-1, 2)) for r in home])
    seeded = {"place": p0["place"].round(3).tolist(), "rms_px": round(rms, 2), "stills": len(home)}
    log(
        f"geomfit: a new board (the records' target, not the store's): placed from {len(home)} stills at {seeded['place']} (x, y mm, yaw deg), rms {rms:.2f} px"
    )
    return seeded


def fit(
    doc: dict,
    rig: dict,
    rows: list[dict],
    max_nfev: int = 300,
    log=print,
    free: list | None = None,
    widen: dict | None = None,
    anchor: bool = True,
    refs: list[dict] | None = None,
    target=None,
) -> dict:
    """The fit of `rows` on the store `doc`'s start: {prob, fit, train, test, held, region, before, anchor, dev, accepted, why}. free: the
    blocks fitted (FREE, model B; a study's other models: ident/geomstudy); widen: (owner, block) -> factor on that prior's sd; anchor:
    the camera re-fitted to the store's mechanism first (host/cal/geomanchor.py: its start and prior; False: the store's camera, as a
    study of the fits before it does); refs: the rulers' plate gaps ({gap_mm, sd_mm, rev}: `ruler_still`); target: the board the records
    saw (their headers'), another than the store's: its place seeded from the home stills (GS.seed_place), its map from zero."""
    from kin.crank import CrankIK  # lazy: defers numba

    vb, p0 = GS.board(doc, rig, target)
    rows = [r for r in rows if len(r["ids"]) >= MIN_CORNERS]
    fr = frames(doc, rows)
    seeded = seed_new_board(doc, rig, vb, p0, rows, fr, target, log)
    tr = [still(r, frame=fr[r.get("rev")]) for r in rows if r["tag"] in ("train", "home", "scan")]  # (scan: a backlash crossed, geomrec scan_line)
    te = [still(r, frame=fr[r.get("rev")]) for r in rows if r["tag"] == "test"]
    if len(tr) < 12:
        raise ValueError(f"geomfit: {len(tr)} train stills (want at least 12)")
    lash = geomread.lash(doc)
    mech = {"legs": geomread.legs(doc), "zero": np.zeros(6), "lash": np.zeros(6) if lash is None else lash}
    blocks = list(FREE if free is None else free)
    if (nf := max(fr.values())) > 0:  # (records of other revs: their frames' offsets, fitted)
        mech["shift"] = np.zeros(6 * nf)
        blocks.append((ID.MECH, "shift"))
        log(f"geomfit: encoder frames { ({k: v for k, v in fr.items() if k is not None}) } (rev -> frame; frame 0 the store's)")
    ik0 = CrankIK(rig)
    prob = ID.Problem({"board": vb}, {"board": p0, ID.MECH: mech}, blocks, ik0, widen=widen or {})
    rulers = []
    for ref in refs or []:
        src, st = ruler_still(rig, ik0.center, ref, rows, fr)
        prob.sources["ruler"], prob.values["ruler"] = src, {}
        rulers.append(st)
    before = budget(views(prob, prob.values, te))
    moved = None
    if anchor:
        own = [s for s in tr if not s.frame]  # (frame 0's: the others' offsets are not known yet)
        if len(own) < 12:
            raise ValueError(f"geomfit: {len(own)} train stills in the store's frame (rev {doc.get('rev')}); the anchor wants at least 12")
        cam, rms = refit(vb, prob.values["board"], prob.ik(prob.values), own)
        moved = {"camera": (cam - prob.values["board"]["camera"]).round(3).tolist(), "rms": rms}
        prob.values["board"]["camera"] = cam
        log(f"geomfit: the camera anchored to the store's mechanism: moved {moved['camera']} (eye mm, turn deg), rms {rms}")
    log(f"geomfit: {len(tr)} train, {len(te)} test stills; held-out before: {before}")
    f = ID.solve(prob, tr + rulers, max_nfev=max_nfev, ftol=1e-5, log=log)
    gaps = [
        {"ruler": st.obs["ruler"].gap_mm, "fit": round(prob.sources["ruler"].predict(p), 2), "frame": st.frame}
        for st, p in zip(rulers, f.poses[len(tr) :], strict=True)
    ]
    v, legs = views(prob, f.values, te), folded_legs(f.values)
    card, reg = budget(v), region(prob.ik0, v)
    dev, lash_deg = deviations(legs), np.degrees(f.values[ID.MECH]["lash"])
    card["lash_deg"], card["zero_deg"] = lash_deg.round(3).tolist(), dev["zero_deg"]
    card["lash_seen"], card["load_untold"] = lash_seen(prob.ik0, f.poses[: len(tr)])  # (the train stills', not the rulers')
    ok, why = verdict(card, lash_deg, reg, gaps)
    cad = cad_dev(prob.ik0, prob.ik(f.values), f.poses[: len(tr)])
    return {
        "prob": prob,
        "fit": f,
        "vb": vb,
        "train": len(tr),
        "test": len(te),
        "held": card,
        "region": reg,
        "before": before,
        "anchor": moved,
        "seeded": seeded,
        "gaps": gaps,
        "frames": {str(k): v for k, v in fr.items() if k is not None},
        "dev": dev,
        "cad": cad,
        "legs": legs,
        "lash": f.values[ID.MECH]["lash"],
        "accepted": ok,
        "why": why,
    }


def folded_legs(values: dict) -> np.ndarray:
    """The legs' 66 with each fitted zero added to its leg's (the store's form: host/emu/geomread.py legs)."""
    m = values[ID.MECH]
    d = np.array(m["legs"], float).reshape(6, MK.NL)
    d[:, MK.NAMES.index("z")] += np.asarray(m.get("zero", np.zeros(6)), float)
    return d.ravel()


def report(res: dict, heads: list[dict], dirs: list[Path]) -> dict:
    f = res["fit"]
    return {
        "recs": [d.name for d in dirs],
        "stills": {"train": res["train"], "test": res["test"]},
        "held_out": res["held"],
        "region": res["region"],
        "held_out_before": res["before"],
        "anchor": res["anchor"],
        "seeded": res["seeded"],
        "gaps": res["gaps"],
        "frames": res["frames"],
        "shift_deg": None if "shift" not in f.values[ID.MECH] else np.degrees(f.values[ID.MECH]["shift"]).round(3).tolist(),
        "deviation": res["dev"],
        "cad": res["cad"],
        "px_rms": f.px_rms,
        "train_crank_rms_deg": None if f.crank_deg is None else round(float(np.sqrt(np.nanmean(f.crank_deg**2))), 4),
        "nfev": f.nfev,
        "status": f.status,
        "accepted": res["accepted"],
        "why": res["why"],
        "encoders": [{k: h.get(k) for k in ("rev", "zero", "turns")} for h in heads],
        "code": provenance.commit(),
        "at": time.strftime("%Y-%m-%dT%H:%M:%S"),
    }


def main() -> None:
    ap = argparse.ArgumentParser(description=(__doc__ or "").split("\n\n")[0])
    ap.add_argument("step", choices=("geom",))
    ap.add_argument("dirs", nargs="+", type=Path)
    ap.add_argument("--no-write", action="store_true", help="report only, even when every record has ended")
    ap.add_argument("--max-nfev", type=int, default=300)
    ap.add_argument("--gap", help="a ruler's plate gap at home, MM[@REV] (REV: the store's rev it was measured at; default the store's now)")
    a = ap.parse_args()

    progress("load", 0.0)
    heads, rows, ended = load(a.dirs)
    store = CalStore(Path(calibration_path()))
    doc = store.read()
    progress("fit", 0.1)
    refs = None
    if a.gap:
        mm, _, rv = a.gap.partition("@")
        refs = [{"gap_mm": float(mm), "rev": int(rv) if rv else doc.get("rev")}]
    res = fit(doc, rig_of(), rows, a.max_nfev, log=lambda s: print(s, flush=True), refs=refs, target=record_target(heads))
    progress("judge", 0.9)
    rep = report(res, heads, a.dirs)
    f = res["fit"]
    secs = GS.sections(res["vb"], f.values["board"], res["legs"], rep, res["lash"])
    (a.dirs[-1] / "fit.json").write_text(json.dumps({**secs, "poses": f.poses.round(4).tolist()}, indent=1))
    wrote = None
    if ended and rep["accepted"] and not a.no_write:  # (a fit not accepted never replaces the sections a consumer reads)
        wrote = GS.write(
            store,
            secs,
            f"geometric identification {','.join(d.name for d in a.dirs)}: region rho {rep['region']['rho']}, held-out crank tip p95 {(rep['held_out'].get('tip_mm') or [None] * 2)[1]} mm",
        ).get("rev")
    print(
        json.dumps(
            {
                "held_out": rep["held_out"],
                "region": rep["region"],
                "before": rep["held_out_before"],
                "deviation": rep["deviation"],
                "cad": rep["cad"],
                "px_rms": rep["px_rms"],
                "gaps": rep["gaps"],
                "accepted": rep["accepted"],
                "why": rep["why"],
                "ended": ended,
                "rev": wrote,
            }
        ),
        flush=True,
    )
    progress("done", 1.0)


if __name__ == "__main__":
    main()
