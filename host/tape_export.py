"""A tape as an hwc.run/1 document (docs/unify-plan/07 P4.3e): offline, one tape at a time, the file the replay page plays.

    uv run python -m host.tape_export TAPE [-o RUNS_DIR] [--name N]

The tape's run_kind picks the maker (a tape/0 file is a legs run): `script` is realrecord.document of its Run (the same code that made
the recording); `legs-run` is the legs bench's run: the joint A of each leg set to the crank angle the encoder read (radians of
r_deg + zero_deg: the frame engine.theta() reads, q_th(i, r + zero)), the rest at the home pose; theta_cmd, theta_read and err (read −
command at t − D, D the run's delay) as extras at 200 fps. G-E1: the crank mapping is trusted only when crank_check() of the tape is within
G_E1_TOL degrees of its theta_read; otherwise meta.drawn says "unverified crank mapping" and the page shows it. Nothing is converted in
bulk: the user picks the tape."""

from __future__ import annotations

import argparse
import hashlib
import sys
from pathlib import Path

import numpy as np

from host import paths, tape, tapestat
from host.tape import Recording

KINDS = ("legs-run", "script")  # run_kind values this exporter knows (a tape/0 file reads as legs-run)
G_E1_TOL = 0.01  # deg: the crank mapping's check against the tape's own theta_read


def crank_check(rec: Recording) -> float | None:
    """G-E1: max over the reads of |theta_read − q_th(i, r_deg + zero_deg)| (deg); None when no tick carries r_deg."""
    z = np.asarray(rec.header.get("zero_deg") or np.zeros(6), float)
    T = [x for x in rec.ticks if x.get("r_deg") is not None and x.get("theta_read") is not None]
    if not T:
        return None
    x = np.array([p["r_deg"] for p in T], float) + z
    th = np.array([p["theta_read"] for p in T], float)
    even = np.arange(6) % 2 == 0  # q_th: 16 − q on the even legs, 16 + q on the odd ones (host/crankrig/crankmap.py)
    return float(np.abs(th - np.where(even, 16 - x, 16 + x)).max())


def _tape_meta(rec: Recording, path: Path) -> dict:
    return {"file": path.name, "sha256": hashlib.sha256(path.read_bytes()).hexdigest(), "schema": rec.schema}


def legs_doc(rec: Recording, path: Path, rig: dict, name: str, label: str) -> dict:
    """The legs run's document: the crank frame as the joint A of each leg, the home pose elsewhere (see the module doc)."""
    from host.hostframe import Aim  # noqa: PLC0415 (MuJoCo: host/hostframe.py -> host/plan.py; this is an offline tool)
    from host.host import ZERO  # noqa: PLC0415
    from host.record import FPS, run_doc  # noqa: PLC0415

    T = [x for x in tapestat.ticks(rec, "commanded") if x.get("r_deg") is not None and x.get("theta_read") is not None]
    if len(T) < 2:
        raise ValueError(f"{path}: fewer than two commanded ticks with a crank read: nothing to draw")
    t = np.array([x["t"] for x in T], float)
    z = np.asarray(rec.header.get("zero_deg") or np.zeros(6), float)
    crank = np.radians(np.array([x["r_deg"] for x in T], float) + z)
    cmd = np.array([x["theta_cmd"] for x in T], float)
    read = np.array([x["theta_read"] for x in T], float)
    st = tapestat.stat(t, cmd, read)
    D = 0.0 if st.get("slow") else st["delay_ms"] * 1e-3
    err = read - np.stack([np.interp(t - D, t, cmd[:, i]) for i in range(6)], 1)
    home = np.asarray(Aim(rig).target(ZERO), float)  # the home pose's joints (6 legs × 6), as realrecord.document solves them
    q = np.tile(home, (len(T), 1, 1))
    q[:, :, 0] = crank  # joint A (the first of each leg) carries the crank angle
    ident = tapestat.identity(rec)
    check = crank_check(rec)
    drawn = "verified crank mapping" if check is not None and check <= G_E1_TOL else "unverified crank mapping"
    meta = {"kind": "tape-legs", "machine": rec.header.get("machine"), "tape": _tape_meta(rec, path), "stat": st, "identity": ident,
            "lossy": tapestat.lossy(rec), "drawn": drawn, "crank_check_deg": check,
            "header": {k: rec.header.get(k) for k in ("fw", "cfg", "mode", "dur", "to", "zero_deg", "turns", "scale", "hz", "git",
                                                      "calibration_sha", "gate")}}
    doc = run_doc(rig, name=name, label=label, fps=float(FPS), t=np.round(t - t[0], 5).tolist(),
                  pose=[ZERO.tolist()] * len(T), setpoint=[ZERO.tolist()] * len(T), q=q.tolist(),
                  setpoint_joints=np.tile(home, (len(T), 1, 1)).tolist(), meta=meta)
    doc["extra"].update({"theta_cmd": cmd.tolist(), "theta_read": read.tolist(), "err": err.tolist()})
    return doc


def script_doc(rec: Recording, path: Path, rig: dict, name: str, label: str) -> dict:
    """A script recording's document: realrecord.document of the tape's Run, with the meta its recording made (host/realrecord.py make)."""
    from host import realrecord  # noqa: PLC0415
    from ident.log import Run  # noqa: PLC0415

    h = rec.header
    keys = ("script", "params", "machine", "fw", "cfg", "git", "calibration_sha")
    meta = {**{k: h[k] for k in keys if k in h}, "rate": h.get("hz"), "ended": rec.end.get("ended") if rec.end else None,
            "tape": _tape_meta(rec, path)}
    if rec.end and rec.end.get("loop") is not None:
        meta["loop"] = rec.end["loop"]
    return realrecord.document(rig, Run.from_tape(path), (rec.end or {}).get("trim"), name, label, meta)


def export(path: str | Path, out_dir: str | Path | None = None, name: str | None = None) -> dict:
    """Write the tape's document into out_dir (default: the runs dir) and return {name, path, samples, kind, problems}."""
    from hwc import run as hwcrun  # noqa: PLC0415

    from host import robotjson  # noqa: PLC0415
    from host.realsession import rig_of  # noqa: PLC0415

    p = Path(path)
    rec = tape.read(str(p))
    kind = rec.header.get("run_kind") or "legs-run"  # (a tape/0 file has no run_kind: a legs run)
    if kind not in KINDS:
        raise ValueError(f"run_kind {kind!r}: one of {list(KINDS)}")
    stem = name or str(rec.header.get("name") or p.name.removesuffix(".gz").removesuffix(".jsonl").removesuffix(".tape"))
    rig = rig_of()
    label = str(rec.header.get("label") or f"tape {p.name}")
    doc = legs_doc(rec, p, rig, stem, label) if kind == "legs-run" else script_doc(rec, p, rig, stem, label)
    out = Path(out_dir) if out_dir is not None else paths.runs_dir()
    out.mkdir(parents=True, exist_ok=True)
    robot = robotjson.robot_of(rig)
    problems = hwcrun.check(doc, robot)
    written = hwcrun.write(out / f"{stem}.json", doc, robot)
    hwcrun.write_index(out)
    return {"name": stem, "path": str(written), "samples": len(doc["t"]), "kind": kind, "problems": [str(x) for x in problems]}


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(prog="python -m host.tape_export", description=(__doc__ or "").splitlines()[0])
    ap.add_argument("tape", help="a tape file (.jsonl or .jsonl.gz)")
    ap.add_argument("-o", "--out", default=None, help="the runs dir to write into (default: the state's runs dir)")
    ap.add_argument("--name", default=None, help="the document's name (default: the tape's own)")
    a = ap.parse_args(argv)
    res = export(a.tape, a.out, a.name)
    print(f"{res['path']}: {res['kind']}, {res['samples']} samples, check: {'ok' if not res['problems'] else res['problems']}")
    return 0 if not res["problems"] else 1


if __name__ == "__main__":
    sys.exit(main())
