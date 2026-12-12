"""The plate IMU's campaign (host/analysis/imurec.py) analysed: its samples mapped to the encoders' clock, the encoders' poses through the
stored identification's kinematics (host/cal/geomstore.py ik: encoder angles in), the holds' camera poses (the stored board model), and
host/cal/imureport.py's identification of it all. Out: <dir>/report.json, and its headline printed.

    SP2_STATE_DIR=~/sp2-state uv run python -m host.analysis.imuana NAME          (a record of imurec)
    SP2_STATE_DIR=~/sp2-state uv run python -m host.analysis.imuana NAME --identify [--save]
        (a hop record's runs through host/cal/imuid.py: the board's lean with sds, the run checks, what is not pinned; --save stores it if its gate passes)
    uv run python -m host.analysis.imuana --synthetic [--secs 60]                   (host/emu/imusim.py's truth, recovered: the dry run)

Clocks. An `esp lines` reply gives each line's age against the hub's now; the tap took its arrival as its own monotonic time at the
reply less that age, and sampled the link time against the same clock (clock.jsonl: a frame's host.t as it came: the latest it can be,
so the offset is their largest difference). The ESP's stamps then map to link time by their least arrival delay (imudyn.host_times);
what is left is the fitted τ."""

from __future__ import annotations

import argparse
import json
import sys
import time
from pathlib import Path

import numpy as np

from core import paths
from core.rig import rig_of
from host.cal import imucal, imuid
from host.cal import imudyn as D
from host.cal import imureport as RP
from host.cal.calstore import CalStore, origin_of
from host.sense import imumount as IM

SEQ_MOD = 1 << 16  # the hub's line seq (host/analysis/imurec.py Tap)
GRID = 0.005  # s: the encoders' poses' grid (each leg read at ~100 Hz: interpolated to it, the FK on it)


def load_imu(d: Path, cfg: IM.Range) -> dict:
    """The tap's lines: (link s arrival, stamp, f g, w rad/s, °C) of every `imu` sample line."""
    off = max(r["t"] - r["mono"] for r in map(json.loads, (d / "clock.jsonl").read_text().splitlines()) if r.get("t") is not None)
    rows, last = [], None
    for ln in (d / "imu.jsonl").read_text().splitlines():  # (in the tap's order; a line again, or one from before, by the 16-bit seq: dropped)
        r = json.loads(ln)
        if last is not None and not 0 < (r["seq"] - last) % SEQ_MOD < SEQ_MOD // 2:
            continue
        last = r["seq"]
        s = IM.parse(r["text"], cfg)
        if s is not None:
            rows.append((r["seq"], r["mono"] + off, s))
    return {
        "arrive": np.array([r[1] for r in rows]),
        "stamp": np.array([r[2][3] for r in rows]),
        "f": np.array([r[2][0] for r in rows]),
        "w": np.array([r[2][1] for r in rows]),
        "temp": np.array([r[2][2] for r in rows]),
        "off": off,
    }


def poses_of(ik, q: np.ndarray) -> np.ndarray:
    out, g = [], np.zeros(6)
    for qi in q:
        g = ik.forward(qi, g) if np.isfinite(qi).all() else g
        out.append(g)
    return np.array(out)


def tape_motion(ik, path: Path) -> D.Motion:
    """A tape's encoder reads (each leg's own, at its own G474 stamp mapped to link time) on a common grid, through the FK."""
    from host.tapes.runlog import RunLog  # lazy: the tape reader

    run = RunLog.from_tape(path)
    reads = [run.host_reads(i) for i in range(6)]  # (the hub's frame: the FK's)
    t0, t1 = max(r[0][0] for r in reads), min(r[0][-1] for r in reads)
    t = np.arange(t0, t1, GRID)
    q = np.column_stack([np.interp(t, *r) for r in reads])
    return D.motion(t, poses_of(ik, q))


def board_of(hdr: dict, rig: dict, holds: list[dict]):
    """(VisionBoard, its values) for the record's stills: the store's, or, when the header names another board (`target`: the one camd
    tracked, #501: the store may not say), that board on the store's camera with its place seeded from the home stills (CAD's FK of the
    encoders), as host/cal/geomfit.py seed_new_board does. A store with no board model: (None, None)."""
    from host.cal import geomstore as GS  # lazy: numba
    from host.cal.boardstore import same_board  # lazy: cv2
    from kin.crank import CrankIK  # lazy: numba
    from vision.target import Target  # lazy: cv2

    target = Target(**hdr["target"]) if hdr.get("target") else None
    try:
        vb, p = GS.board(hdr["store"], rig, target)
    except Exception:  # noqa: BLE001 no board model stored: the holds' camera tilts are left out
        return None, None
    if target is not None and not same_board(target, GS.target_of(hdr["store"])):
        home = [h for h in holds if h.get("home") and h.get("ids")][:8]
        if not home:
            raise ValueError("imuana: the record's board is not the store's and it has no home still to place it from")
        ik0 = CrankIK(rig)
        p["place"], _ = GS.seed_place(
            vb,
            p,
            [ik0.forward(np.asarray(h["q"], float)) for h in home],
            [(np.asarray(h["ids"], int), np.asarray(h["px"], float).reshape(-1, 2)) for h in home],
        )
    return vb, p


def hold_data(ik, d: Path, imu: dict, tmap: np.ndarray, tau: float, vb=None, values=None, errors: list | None = None) -> tuple:
    """Per hold with a still: (R encoders, IMU mean f, R camera or None, the hold's span in link s). A still the camera cannot place is
    None, and what it raised is kept in `errors` (every one failing says the board model, not the stills: #501's 12-05 record, whose store
    named no target, failed 40 of 40 on an index error that was swallowed)."""
    from host.sense.board import BoardObs  # lazy: cv2

    Re, fm, Rc, spans = [], [], [], []
    for r in map(json.loads, (d / "holds.jsonl").read_text().splitlines()):
        if "q" not in r:
            continue
        a, b = r["mono0"] + imu["off"], r["mono1"] + imu["off"]  # the hold's own span (a camera still's `mono` is its one exposure: no span)
        j = (tmap >= a + tau) & (tmap <= b + tau)
        if j.sum() < 50:
            continue
        pose = ik.forward(np.asarray(r["q"], float), np.zeros(6))
        Re.append(D.rotations(pose[None])[0])
        fm.append(imu["f"][j].mean(axis=0))
        spans.append((a, b))
        cam = None
        if vb is not None and r.get("ids"):
            try:
                cam = D.rotations(vb.estimate(BoardObs(np.asarray(r["ids"]), np.asarray(r["px"], float)), values)[0][None])[0]
            except Exception as e:  # noqa: BLE001 a still the camera cannot place: no camera tilt for it, and why
                cam = None
                if errors is not None:
                    errors.append(f"{type(e).__name__}: {e}")
        Rc.append(cam)
    return np.array(Re).reshape(-1, 3, 3), np.array(fm).reshape(-1, 3), Rc, spans


def camera_tilts(st: D.StaticFit, A: np.ndarray, R_cam: list, f_h: np.ndarray) -> list:
    """rad per hold: the vertical the IMU reads against the one the camera's attitude says (None: no camera pose)."""
    from scipy.spatial.transform import Rotation

    v = Rotation.from_rotvec([st.level[0], st.level[1], 0.0]).apply(D.EZ)
    out = []
    for Rc, f in zip(R_cam, f_h, strict=True):
        if Rc is None:
            out.append(None)
            continue
        seen = ((f - st.b) / st.k) @ A.T
        out.append(float(np.arccos(np.clip(seen @ (Rc.T @ v) / np.linalg.norm(seen), -1, 1))))
    return out


def camera_summary(hdr: dict, R_cam: list, errors: list[str]) -> dict:
    """What the camera did with the holds' stills: placed, failed, the first reason; every one failing is said on stderr (#501)."""
    seen = sum(c is not None for c in R_cam)
    if errors and not seen:
        print(f"imuana: the camera placed none of {len(errors)} stills ({errors[0]}): the board model is not the record's board", file=sys.stderr)
    return {"placed": seen, "failed": len(errors), "first_error": errors[0] if errors else None, "board": "named" if hdr.get("target") else "store's"}


def analyse(d: Path) -> dict:
    from host.cal import geomstore as GS  # lazy: numba

    hdr = json.loads((d / "header.json").read_text())
    cfg = next((c for c in map(IM.parse_cfg, hdr.get("cfg", [])) if c is not None), IM.Range(*hdr["range"]))
    rig = rig_of()
    ik = GS.ik(hdr["store"], rig)
    imu = load_imu(d, cfg)
    t = D.host_times(imu["stamp"], imu["arrive"])
    ms = [tape_motion(ik, Path(r["tape"])) for r in map(json.loads, (d / "motions.jsonl").read_text().splitlines())]
    mount = IM.plate_frame(rig=rig)
    A_cad = IM.candidates(mount)[IM.FRAME]  # (the bench's frame, 12-04: the gyro fit's prior)
    g0 = D.fit_gyro(ms, t, imu["w"], A_cad)  # (the joint fit's τ: the holds' IMU means are taken that late)
    rows = [r for r in map(json.loads, (d / "holds.jsonl").read_text().splitlines()) if "q" in r]
    vb, values = board_of(hdr, rig, rows)
    cam_errors: list[str] = []
    R_h, f_h, R_cam, spans = hold_data(ik, d, imu, t, g0.tau, vb, values, cam_errors)
    doc = RP.summary(ms, t, imu["w"], imu["f"], R_h, f_h, mount.r, A_cad, spans, cfg.gyro_bw_hz)
    doc["camera"] = camera_summary(hdr, R_cam, cam_errors)
    fits = doc.pop("_fits", None)
    if fits is not None:
        cam = camera_tilts(fits["static"], fits["gyro"].A, R_cam, f_h)
        doc["static"]["tilt_vs_camera_deg"] = [None if c is None else float(np.degrees(c)) for c in cam]
    doc["clock"] = {
        "samples": int(len(t)),
        "span_s": float(t[-1] - t[0]) if len(t) else 0.0,
        "temp_c": [float(imu["temp"].min()), float(imu["temp"].max())] if len(t) else None,
    }
    doc["cad"] = {"r_mm": mount.r.tolist(), "note": mount.note}
    return doc


def identity(d: Path) -> dict:
    """The record's runs (its motions' tapes, each one run) through host/cal/imuid.py: the board's lean with its sd, the runs' check, what is not pinned."""
    from host.cal import geomstore as GS  # lazy: numba

    hdr = json.loads((d / "header.json").read_text())
    cfg = next((c for c in map(IM.parse_cfg, hdr.get("cfg", [])) if c is not None), IM.Range(*hdr["range"]))
    rig = rig_of()
    ik = GS.ik(hdr["store"], rig)
    imu = load_imu(d, cfg)
    t = D.host_times(imu["stamp"], imu["arrive"])
    ms = [tape_motion(ik, Path(r["tape"])) for r in map(json.loads, (d / "motions.jsonl").read_text().splitlines())]
    return imuid.identify(ms, t, imu["w"], imu["f"], IM.candidates(IM.plate_frame(rig=rig))[IM.FRAME])


def save_identity(doc: dict, source: str, calib: Path | None = None) -> str:
    """Store `doc`'s identification (host/cal/imuid.py; its gate passed) as the calibration file's `imu` section (actor ident:imu), the lever arm
    the stored section has kept. What was written."""
    store = CalStore(calib)
    now = time.strftime("%Y-%m-%dT%H:%M:%S")

    def put(d: dict) -> None:
        d[imucal.KEY] = imucal.section_of_identity(doc, source, now, (d.get(imucal.KEY) or {}).get("r_mm"))

    new = store.update(imucal.ACTOR, f"imu calibration (identification) from {source}", put, origin=origin_of(imucal.ACTOR))
    b = doc["lean"]["board_deg"]
    return f"{store.path} rev {new.get('rev')}: imu from {source}: board {b['about_plate_x']:+.2f}° {b['about_plate_y']:+.2f}° {b['about_plate_z']:+.2f}° about the plate's x y z"


def level(d: Path) -> dict:
    """The base's level from a record's stills alone (imurec `level`): host/cal/imuid.py level_from_stills through the stored section's mount."""
    from host.cal import geomstore as GS  # lazy: numba

    hdr = json.loads((d / "header.json").read_text())
    sec = hdr["store"].get(imucal.KEY)
    if sec is None:
        raise ValueError(f"no `{imucal.KEY}` section in the record's store: identify the mount first (imurec calibrate)")
    cfg = next((c for c in map(IM.parse_cfg, hdr.get("cfg", [])) if c is not None), IM.Range(*hdr["range"]))
    imu = load_imu(d, cfg)
    t = D.host_times(imu["stamp"], imu["arrive"])
    R, f, _, _ = hold_data(GS.ik(hdr["store"], rig_of()), d, imu, t, float(sec["gyro"]["tau_s"]), None, None)
    return imuid.level_from_stills(R, f, np.asarray(sec["A"], float).reshape(3, 3), np.asarray(sec["accel"]["k"], float))


def save_level(doc: dict, source: str, calib: Path | None = None) -> str:
    """Store `level`'s result (no `why`) into the calibration file's `imu` section (actor ident:imu): the level and the accelerometer; the
    mount and the gyro stay. What was written."""
    if doc["why"]:
        raise ValueError("the level did not pass its gate: " + "; ".join(doc["why"]))
    store = CalStore(calib)

    def put(d: dict) -> None:
        sec = d[imucal.KEY]
        sec["level_rad"] = np.radians(doc["level_deg"]).tolist()
        sec["accel"] = {"k": doc["k"], "bias_g": doc["bias_g"]}
        if "lean" in sec:
            sec["lean"] |= {"base_level_deg": doc["level_deg"], "base_level_sd_deg": doc["level_sd_deg"]}
        sec["level_source"], sec["at"] = source, time.strftime("%Y-%m-%dT%H:%M:%S")

    new = store.update(imucal.ACTOR, f"imu base level from {source}", put, origin=origin_of(imucal.ACTOR))
    x, y = doc["level_deg"]
    return f"{store.path} rev {new.get('rev')}: base level {x:+.2f}° {y:+.2f}° (roll, pitch to command to be level) from {source}"


def synthetic(secs: float) -> dict:
    """host/emu/imusim.py's record (its truth: the CAD's mount turned 2.7°, the lever arm 5.4 mm off) through the same identification."""
    from scipy.spatial.transform import Rotation

    from host.emu import imusim as S  # lazy: scipy, and only the synthetic run needs it

    mount = IM.plate_frame()
    A = IM.candidates(mount)[0] @ Rotation.from_rotvec(np.radians([1.5, -2.0, 1.0])).as_matrix()
    tr = S.Truth(A=A, r=mount.r + np.array([3.0, -2.0, 4.0]))
    rec = S.record(tr, secs=secs)
    t = D.host_times(rec["stamp"], rec["arrive"])
    m = D.motion(rec["enc_t"], rec["enc_pose"])
    sp = D.holds(m)
    g = D.fit_gyro(m, t, rec["w"], IM.candidates(mount)[0])
    R, fm = D.hold_means(m, t, rec["f"], g.tau, sp)
    doc = RP.summary([m], t, rec["w"], rec["f"], R, fm, mount.r, IM.candidates(mount)[0], sp)
    doc.pop("_fits", None)
    doc["truth"] = {
        "A_vs_cad_deg": float(np.degrees(D.angle(A, IM.candidates(mount)[0]))),
        "r_mm": tr.r.tolist(),
        "level_deg": np.degrees(tr.level).tolist(),
        "kg": tr.kg.tolist(),
        "ka": tr.ka.tolist(),
        "ba_g": tr.ba.tolist(),
        "bg_dps": np.degrees(tr.bg).tolist(),
        "tau_ms": (tr.lag + 0.002) * 1e3,
    }
    return doc


def headline(doc: dict) -> str:
    g = doc["gyro"]["joint"]
    out = [
        f"gyro: τ {g['tau_ms']:.2f} ms, |ω| corr {g['corr']:.4f}, k {np.round(g['k'], 4).tolist()}, rms {g['rms_dps']:.3f} °/s, "
        f"mount {doc['gyro'].get('vs_cad_deg', float('nan')):.2f}° from the CAD's, spread {doc['gyro']['mount_spread_deg']:.3f}°"
    ]
    if "static" in doc:
        s = doc["static"]
        out.append(
            f"static ({doc['holds']} holds): level {np.round(s['level_deg'], 3).tolist()}° ± {np.round(s['level_sd_deg'], 3).tolist()}, "
            f"k {np.round(s['k'], 4).tolist()}, bias {np.round(s['bias_g'], 4).tolist()} g, tilt vs encoders rms "
            f"{np.sqrt(np.mean(np.square(s['tilt_vs_encoders_deg']))):.3f}°"
        )
        out.append(f"lever: r {np.round(doc['lever']['r_mm'], 1).tolist()} mm, {np.round(doc['lever']['vs_cad_mm'], 1).tolist()} from the CAD's")
    if "floor" in doc and doc["floor"].get("holds"):
        fl = doc["floor"]
        out.append(
            f"floor: gyro {np.round(fl['gyro_dps_rthz'], 4).tolist()} °/s/√Hz, accel {np.round(fl['accel_ug_rthz'], 0).tolist()} µg/√Hz, 1 s tilt {fl['tilt_1s_deg']:.4f}°"
        )
    return "\n".join(out)


def save(doc: dict, source: str, calib: Path | None = None) -> str:
    """Store `doc`'s calibration as the calibration file's `imu` section (host/cal/imucal.py), its one writer (actor ident:imu); what was
    written. Offline: run by hand, no zero, current or machine state moves (tests/test_write_path_guard.py PROVEN offline)."""
    sec = imucal.section(doc, source, time.strftime("%Y-%m-%dT%H:%M:%S"))
    store = CalStore(calib)

    def put(d: dict) -> None:
        d[imucal.KEY] = sec

    new = store.update(imucal.ACTOR, f"imu calibration from {source}", put, origin=origin_of(imucal.ACTOR))
    return f"{store.path} rev {new.get('rev')}: imu from {source} (accel bias {np.round(np.asarray(sec['accel']['bias_g']) * 1e3, 1).tolist()} mg, tilt rms {sec['rms']['tilt_deg']:.3f}°)"


def main() -> None:
    ap = argparse.ArgumentParser(description=(__doc__ or "").split("\n\n")[0])
    ap.add_argument("name", nargs="?")
    ap.add_argument("--synthetic", action="store_true")
    ap.add_argument("--secs", type=float, default=60.0)
    ap.add_argument(
        "--identify",
        action="store_true",
        help="the record's runs through host/cal/imuid.py (the board's lean with sds, the run check, what is not pinned); with --save, store it if its gate passes",
    )
    ap.add_argument("--report", type=Path, default=None, help="an identification report (report.json, or a deep.json of the same shape) to save")
    ap.add_argument("--save", action="store_true", help="store the report's mount, gains, biases and level as the calibration's `imu` section")
    ap.add_argument("--calib", type=Path, default=None, help="the calibration file to save into (default: the host's)")
    a = ap.parse_args()
    if a.report is not None:
        doc = json.loads(a.report.read_text())
        if a.save:
            print(save(doc, a.report.parent.name, a.calib))
        print(headline(doc))
        return
    if a.synthetic:
        doc = synthetic(a.secs)
    elif a.name and a.identify:
        d = paths.imu_dir(a.name)
        doc = identity(d)
        (d / "identity.json").write_text(json.dumps(doc, indent=1))
        print("\n".join(imuid.lines(doc)))
        if a.save:
            print(save_identity(doc, a.name, a.calib))
        raise SystemExit(0 if doc["gate"]["pass"] else 1)
    elif a.name:
        d = paths.imu_dir(a.name)
        doc = analyse(d)
        (d / "report.json").write_text(json.dumps(doc, indent=1))
        if a.save:
            print(save(doc, a.name, a.calib))
    else:
        raise SystemExit("imuana: NAME (an imurec record) or --synthetic")
    print(headline(doc))
    if a.synthetic:
        json.dump(doc["truth"], sys.stdout)
        print()


if __name__ == "__main__":
    main()
