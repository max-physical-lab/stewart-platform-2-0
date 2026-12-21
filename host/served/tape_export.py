"""The one builder of the replay page's runs (hwc.run/1 documents), and a tape's export to one.

    uv run python -m host.served.tape_export TAPE [-o RUNS_DIR] [--name N]

Every hwc.run/1 document is built in this module and written by `write_doc`, the only caller of hwc.run's make and write:
- `legs-run` tape: `legs_doc`, the legs bench's run: the joint A of each leg set to the crank angle the encoder read (radians of
  r_deg + zero_deg: the frame engine.theta() reads, to_target(r + zero)), the rest at the home pose; theta_cmd, theta_read and err (read −
  command at t − D, D the run's delay) as extras at 200 fps. The crank mapping is trusted only when crank_check() of the tape is within
  G_E1_TOL degrees of its theta_read; otherwise meta.drawn says "unverified crank mapping" and the page shows it.
- `script` tape: `script_doc` → `script_document`, a served script's run (host/served/realrecord.py make writes the tape, then exports it);
  its meta is the header's `meta`, the whole meta the recording made.
- a simulated trial (evals/record.py): `run_doc` takes the arrays of its run (ball, truth, estimate), which no tape carries.

Nothing is converted in bulk: the user picks the tape."""

from __future__ import annotations

import argparse
import hashlib
import sys
from collections.abc import Callable
from pathlib import Path
from typing import TYPE_CHECKING

import numpy as np
from hwc import run as hwcrun

from core import paths
from core.rig import rig_of
from host.base import tracking
from host.safety.ladder import loop_health
from host.link import reads as rd
from host.rules import robotjson
from host.served import runbundle
from host.rules.rigmap import to_target
from host.tapes import imutape, tape, tapename, tapestat
from host.tapes.jsonsafe import json_safe
from host.tapes.tape import TapeFile, run_meta
from plant import joints
from hw.drop import judge_table

if TYPE_CHECKING:
    from host.tapes.runlog import RunLog, SentLog

FPS = 200  # a sample every 5 ms
KINDS = ("legs-run", "script", "session")  # run_kind values this exporter knows (a tape/0 file reads as legs-run)
G_E1_TOL = 0.01  # deg: the crank mapping's check against the tape's own theta_read


def rows(a: np.ndarray, digits: int = 4) -> list:
    return [[None if np.isnan(x) else round(float(x), digits) for x in r] for r in a]


def setpoint_joints(rig: dict, cmd) -> np.ndarray:
    """The joint vector of each setpoint (n×6×6 rad), one IK branch tracked along the run (each from the
    last), unwrapped in time: the page interpolates between samples."""
    from space.tracked_platform import (
        Platform,
    )  # (the numba kernels: imported where a run is built)  # lazy: defers numba

    P, out = Platform(rig), []
    for pose in cmd:
        r = P.solve(pose)
        if not r.ok:
            legs = np.flatnonzero(~r.legs_ok).tolist()
            raise RuntimeError(f"the setpoint {np.round(pose, 3).tolist()} does not close (legs {legs})")
        out.append(r.q)
    return np.unwrap(np.array(out), axis=0)


def run_doc(
    rig: dict,
    *,
    name: str,
    label: str,
    t,
    pose,
    setpoint,
    q,
    setpoint_joints,
    meta: dict,
    fps: float = FPS,
    ball_pos=None,
    ball_quat=None,
    truth=None,
    est=None,
) -> dict:
    """The hwc.run/1 document of one run: the machine's q (36 per sample, from the 6×6 of each) and base pose, this machine's own
    per-sample arrays under `extra` (the ball's, when there is one: a script of the served machine has none), what is not per sample under
    `meta`. The arrays come in the digits the page draws them in; `q` and the per-sample arrays may be numpy arrays, which the document
    keeps as they are until it is written (hwc.run.make: a long run as Python floats is several times its arrays)."""
    flat = np.asarray(q, float).reshape(len(q), -1)
    ball = {"ball_pos": ball_pos, "ball_quat": ball_quat, "truth": truth, "est": est}
    return hwcrun.make(
        robotjson.robot_of(rig),
        name=name,
        label=label,
        fps=fps,
        scene=robotjson.SCENE,
        t=t,
        q=flat,
        base=[{"pose": p} for p in pose],
        meta=json_safe({"settle_mm": judge_table()["settle"], **meta}),
        extra={
            "setpoint": setpoint,
            "setpoint_joints": setpoint_joints,
            **{k: v for k, v in ball.items() if v is not None},
        },
    )


def known_runs(out: Path, own: dict | None = None) -> Callable[[str], dict | None]:
    """hwc's index `known` for the runs of `out`: a run's label and kind from its manifest (runbundle.manifest_fields, a current one only).
    `own`: the document just written, whose manifest is written after it (export) and is not there yet: its own label and meta.kind."""

    def known(name: str) -> dict | None:
        if own is not None and name == own["name"]:
            return {"label": own.get("label"), "kind": (own.get("meta") or {}).get("kind")}
        m = runbundle.manifest_fields(out / f"{name}.json")
        return None if m is None else {"label": m.get("label"), "kind": m.get("kind")}

    return known


def write_doc(out: Path, doc: dict, rig: dict | None = None) -> Path:
    """<out>/<name>.json, checked against the robot document of `rig` (default: the built assets' rig JSON; hwc.run.write: a NaN or
    inf in q, base or extra, which is a run that diverged, and a mismatch are refused with a ConfigError), and <out>/index.json made
    again. The one writer of the replay page's runs."""
    robot = robotjson.robot_of(rig_of() if rig is None else rig)
    path = hwcrun.write(out / f"{doc['name']}.json", doc, robot)
    hwcrun.write_index(out, known=known_runs(out, own=doc))
    return path


def reindex(out: Path) -> None:
    """The replay page's list (hwc's index of the runs folder) made again (a run left it)."""
    hwcrun.write_index(out, known=known_runs(out))


def _zero_deg(rec: TapeFile) -> np.ndarray | None:
    """The header's zero offset (6, deg), or None when it carries none usable: an absent offset is unknown, never a guessed zero (#1677)."""
    z = rec.header.get("zero_deg")
    if z is None:
        return None
    try:
        z = np.asarray(z, float)
    except (TypeError, ValueError):
        return None
    return z if z.shape == (6,) else None


def crank_check(rec: TapeFile) -> float | None:
    """Max over the reads of |theta_read − to_target(r_deg + zero_deg)| (deg), the crank mapping's check; None when no tick carries
    r_deg or the header carries no usable zero_deg."""
    T = [x for x in rec.ticks if x.get("r_deg") is not None and x.get("theta_read") is not None]
    if not T or (z := _zero_deg(rec)) is None:
        return None
    x = np.array([p["r_deg"] for p in T], float) + z
    th = np.array([p["theta_read"] for p in T], float)
    return float(np.abs(th - to_target("crank", x)).max())  # the one map (host/rules/rigmap.py)


def _tape_meta(rec: TapeFile, path: Path) -> dict:
    return {"file": path.name, "sha256": hashlib.sha256(path.read_bytes()).hexdigest(), "schema": rec.schema}


def imu_streams(rec: TapeFile, origin: float, end: float) -> dict:
    """The document's `meta.streams`: the plate IMU's samples of the tape (host/tapes/imutape.py) on the document's own time (s from `origin`,
    the tape time its t starts at), the samples within [0, end] only. {} when none is in that span (a tape from before #423, or no ESP), so the
    key is absent and the page draws no strip. hwc.run/1 has no streams key of its own (its schema is closed), so the series rides in meta under
    the name the schema will take; its time base is its own (200 Hz, not the frames'), so it is not a per-frame array."""
    im = imutape.of(rec)
    t = np.round(
        im.t - origin, 5
    )  # (the document's own grid: its t is rounded to 5 digits, so the span is tested on that grid too)
    keep = (t >= 0) & (t <= round(end, 5))
    if not keep.any():
        return {}
    imu = {"t": t[keep].tolist(), "f": rows(im.f[keep], 4), "w": rows(im.w[keep], 5)}  # (g; rad/s)
    if (
        im.assumed
    ):  # (no range answer in the tape: decoded at the reset ranges, a guess: said, not silently half scale, #490)
        imu["range_assumed"] = True
    return {"streams": {"imu": imu}}


def legs_doc(rec: TapeFile, path: Path, rig: dict, name: str, label: str) -> dict:
    """The legs run's document: the crank frame as the joint A of each leg, the home pose elsewhere (see the module doc). Refuses
    (ValueError) a tape whose header carries no usable zero_deg: drawn at a guessed zero offset, its legs would show a measured
    zero error that was never measured (#1677)."""
    from host.base.aim import Aim  # lazy: defers numba
    from host.session.host import ZERO  # lazy: defers numba

    T = [x for x in tapestat.ticks(rec, "commanded") if x.get("r_deg") is not None and x.get("theta_read") is not None]
    if len(T) < 2:
        raise ValueError(f"{path}: fewer than two commanded ticks with a crank read: nothing to draw")
    t = np.array([x["t"] for x in T], float)
    if (z := _zero_deg(rec)) is None:
        raise ValueError(
            f"{path}: no usable zero_deg in the header: nothing to draw (the crank reads are angles from the zero offset)"
        )
    crank = np.radians(np.array([x["r_deg"] for x in T], float) + z)
    cmd = np.array([x["theta_cmd"] for x in T], float)
    read = np.array([x["theta_read"] for x in T], float)
    st = tapestat.stat(t, cmd, read)
    D = 0.0 if st.get("slow") else st["delay_ms"] * 1e-3
    err = read - np.stack([np.interp(t - D, t, cmd[:, i]) for i in range(6)], 1)
    home = np.asarray(Aim(rig).target(ZERO), float)  # the home pose's joints (6 legs × 6), the frame solver's
    q = np.tile(home, (len(T), 1, 1))
    q[:, :, 0] = crank  # joint A (the first of each leg) carries the crank angle
    ident = tapestat.identity(rec)
    check = crank_check(rec)
    drawn = "verified crank mapping" if check is not None and check <= G_E1_TOL else "unverified crank mapping"
    meta = {
        "kind": "tape-legs",
        "machine": rec.header.get("machine"),
        "tape": _tape_meta(rec, path),
        "stat": st,
        "identity": ident,
        "lossy": tapestat.lossy(rec),
        "drawn": drawn,
        "crank_check_deg": check,
        "header": {
            k: rec.header.get(k)
            for k in (*tape.PROVENANCE_KEYS, "mode", "dur", "to", "zero_deg", "turns", "scale", "hz", "gate")
        },
        **imu_streams(rec, float(t[0]), float(t[-1] - t[0])),  # (the document's t starts at t[0])
    }
    doc = run_doc(
        rig,
        name=name,
        label=label,
        fps=float(FPS),
        t=np.round(t - t[0], 5).tolist(),
        pose=[ZERO.tolist()] * len(T),
        setpoint=[ZERO.tolist()] * len(T),
        q=q,
        setpoint_joints=np.tile(home, (len(T), 1, 1)).tolist(),
        meta=meta,
    )
    doc["extra"].update({"theta_cmd": cmd.tolist(), "theta_read": read.tolist(), "err": err.tolist()})
    return doc


def crank_reads(q: np.ndarray) -> np.ndarray | None:
    """The reads' rows for the document (it holds no NaN): a row not read yet (a machine still booting) is the nearest row that was; None when no row was."""
    ok = np.isfinite(q).all(axis=1)
    if not ok.any():
        return None
    near = np.maximum.accumulate(np.where(ok, np.arange(len(q)), -1))  # the last good row at or before each
    near = np.where(near >= 0, near, int(np.argmax(ok)))  # before the first good row: the first
    return np.round(q[near], 6)


def _put_reads(doc: dict, run, idx, trim) -> None:
    """The cranks' reads, rad, trim applied (a playback's `host.q`), into the document's extra when there are any."""
    if (reads := crank_reads(run.read_q[idx] + trim)) is not None:
        doc["extra"]["read"] = reads


def _tracking(
    doc: dict, run, idx: np.ndarray, pose: list, sp: np.ndarray, start: float | None, end: float | None
) -> dict:
    """The script's score (host/base/tracking.py) over its stretch, with the reads' age and the cranks' lag and following (`RunLog.read_cranks`); the
    document keeps the reads' age per sample and leg (`extra.read_age`, ms; null: not read yet)."""
    age = run.read_ages(idx)
    doc["extra"]["read_age"] = [[None if not np.isfinite(a) else round(float(a) * 1000, 1) for a in row] for row in age]
    lag, follow = run.read_cranks(idx)
    got = tracking.score(
        doc["t"],
        pose,
        sp,
        start=start,
        end=end,
        age=_worst(age),
        fresh_s=rd.READ_FRESH,
        lag_deg=_worst(lag),
        follow_deg=_worst(follow),
        age_legs=age,
    )
    if start is not None and (spans := _segments(doc["meta"])):
        parts = (
            tracking.score(doc["t"], pose, sp, start=start + a, end=start + b, age=_worst(age), fresh_s=rd.READ_FRESH)
            for a, b in spans
        )
        got["track_mm_by_segment"] = [p["track_mm"]["max"] if "track_mm" in p else None for p in parts]
    return got


def _segments(meta: dict) -> list[tuple[float, float]]:
    """(start, end) s in the script of the generator's segments (a waypoint's move and dwell, `compile`'s predicted.segments); [] when it has none,
    or they no longer add up to the script's length (the recipe only labels a score: the samples are the routine, host/routines/model.py)."""
    from host.routines.generators import GENERATORS  # lazy: scipy

    recipe = meta.get("recipe") or {}
    own = GENERATORS.get(recipe.get("gen", ""))
    if own is None or not hasattr(own, "segments"):
        return []
    try:
        spans = own.segments(recipe["params"])
    except (KeyError, TypeError):
        return []
    return spans if spans and abs(spans[-1][1] - meta["script_T"]) < 0.05 else []


def read_age_s(doc: dict) -> np.ndarray | None:
    """(n,) s: the oldest leg's read age at each sample of a recording's document (`extra.read_age`, ms per leg), NaN: a leg not read yet; what
    tracking.score takes as `age`, so a reader of the file gets the recording's own score (#633, #635). None: the document keeps no ages."""
    ms = doc["extra"].get("read_age")
    return None if ms is None else _worst(np.array(ms, float) / 1000)


def _worst(a: np.ndarray) -> np.ndarray:
    """(n,) the largest of each sample's six legs; NaN where any leg has no value (a drive not read yet: the sample is not judged)."""
    return np.where(np.isnan(a).any(axis=1), np.nan, a.max(axis=1))


def _measured_host(rig: dict, meta: dict):
    """The host whose FK gives a run's measured pose: on the legs the session drove (`meta.legs_geom`, ServedRecording.attach), else CAD's (#931)."""
    from host.session.host import Host  # lazy: defers numba

    ref = Host(rig)
    if (geom := meta.get("legs_geom")) is not None:
        from host.cal import geomstore as GS  # lazy: defers numba

        ref.use_ik(GS.ik(geom, rig), geom)
    return ref


def script_document(rig: dict, run, trim, name: str, label: str, meta: dict, sent: SentLog | None = None) -> dict:
    """The hwc.run/1 document of a served script's `run` (host/tapes/runlog.py RunLog). Its samples: `t` from the first tick, a sample every
    tick/`step` (about FPS a second); `q` the machine's joints at the pose the encoders say (their reads, trim applied, through the host's
    FK), `base.pose` that pose; `extra.setpoint` and `extra.setpoint_joints` the host's setpoint and its joints. Joints are solved by the one
    function the live frames use (host/session/hostframe.py Aim.target, a pose past the reach keeps the last), then unwrapped in time as the
    setpoint's are. No ball, camera or estimate: `meta.kind` is "script".
    `sent` (the runner's per-tick (t, angles), when there is one; else the run's own `sent_log`): extra.sent, one row per sample, the
    angles the host sent that tick."""
    from host.session.host import ZERO  # lazy: defers numba
    from host.base.aim import Aim  # lazy: defers numba

    sent = run.sent_log if sent is None else sent
    d = np.diff(run.tick_t)
    dt = float(
        np.median(d[d > 0])
    )  # (a loop catching up under load ticks twice at one host time: no time passed, so none in the median)
    step = max(1, round(1 / FPS / dt))
    idx = np.arange(0, len(run.tick_t), step)
    idx = idx[
        np.concatenate([[True], np.diff(run.tick_t[idx]) > 0])
    ]  # (a document's samples are strictly later: the repeat of a time is no sample)
    ref, aim = _measured_host(rig, meta), Aim(rig)
    trim = np.zeros(6) if trim is None else np.asarray(trim, float)
    pose, last = [], ZERO.copy()
    for i in idx:
        q = run.read_q[i] + trim
        last = ref.fk(q) if np.isfinite(q).all() else last  # (a read not there yet: the pose before)
        pose.append(last)
    qs, at = (
        np.empty((len(pose), 6, 6)),
        None,
    )  # (filled as it is solved: a list of 36 floats a sample is several times the array)
    for k, p in enumerate(pose):
        at = aim.target(p) or at or aim.target(ZERO)
        qs[k] = at
    qs = np.unwrap(qs, axis=0)
    sp = run.setpoint[idx]
    doc = run_doc(
        rig,
        name=name,
        label=label,
        fps=round(1 / (dt * step), 1),
        t=np.round(run.tick_t[idx] - run.tick_t[0], 5).tolist(),
        q=np.round(qs, joints.DIGITS),
        pose=[np.round(p, 4).tolist() for p in pose],
        setpoint=np.round(sp, 4),
        setpoint_joints=np.round(setpoint_joints(rig, sp), joints.DIGITS),
        meta={"kind": "script", **meta, "trim": trim.tolist()},
    )
    if (
        st0 := meta.get("script_t0")
    ) is not None:  # the script's start (host s, after the way home) in the document's own t (#416)
        doc["meta"]["script_t"] = round(float(st0) - float(run.tick_t[0]), 5)
    _put_reads(doc, run, idx, trim)
    window = (
        doc["meta"].get("script_t"),
        doc["meta"].get("script_T"),
    )  # (the script's own stretch of the run, not the way home before it)
    start, end = (None, None) if None in window else (window[0], window[0] + window[1])
    doc["meta"]["tracking"] = {
        **_tracking(doc, run, idx, pose, sp, start, end),
        **loop_health(doc["meta"].get("loop"), doc["meta"].get("machine")),
    }
    if sent is not None:
        st, sq = sent.arrays()
        if len(st) == len(run.tick_t) and np.array_equal(st, run.tick_t):
            if (
                rows_sent := crank_reads(sq[idx])
            ) is not None:  # (NaN for a leg with no read while the pose is lost: the reads' rule, #880)
                doc["extra"]["sent"] = rows_sent  # (the samples' rows: the sent angles, rad, as the host sent them)
        else:  # the tap and the sends disagree: the run is still recorded, without the sent angles, and says so
            doc["meta"]["sent_mismatch"] = [len(st), len(run.tick_t)]
    return doc


def script_doc(rec: TapeFile, run: RunLog, path: Path, rig: dict, name: str, label: str) -> dict:
    """A script tape's document: script_document of the tape's RunLog `run` (RunLog.read_tape: the same pass as `rec`, so the tape is read once),
    with the meta its recording made (tape.run_meta: the header's `meta`, or the run keys of a tape written before it), the provenance keys
    from the header, `ended` and `loop` from the end line, and the tape's identity. The sent samples are the tape's sent events when the run
    had a sender (the end line's `sent_samples` is null otherwise), so an empty sender is still a mismatch, as it was before the tape."""
    from host.tapes.runlog import SentLog  # lazy: defers cv2/numba

    h, end = rec.header, rec.end or {}
    t0 = float(run.tick_t[0])  # (the tape's first tick: the document's t starts there)
    prov = {k: h[k] for k in tape.PROVENANCE_KEYS if k in h}
    rate = {} if h.get("hz") is None else {"rate": h["hz"]}  # (no sender, no rate: the key is absent, not null)
    meta = {**prov, **rate, **run_meta(h), "ended": end.get("ended"), "tape": _tape_meta(rec, path)}
    if end.get("loop") is not None:
        meta["loop"] = end["loop"]
    logged = [e for e in rec.events if e.get("type") == "log"]
    if (
        end.get("log_events") is not None
    ):  # a session recording: its event log's lines, in the document's time (s from the first tick)
        meta["events"] = [{"t": round(e["t"] - t0, 5), "kind": e["what"], **e["fields"]} for e in logged]
        meta["events_dropped"] = end.get("log_events_dropped", 0)
    sent = (
        None if end.get("sent_samples") is None else run.sent_log or SentLog()
    )  # (RunLog.read_tape keeps no log that is empty)
    doc = script_document(rig, run, end.get("trim"), name, label, meta, sent)
    doc["meta"].update(imu_streams(rec, t0, doc["t"][-1]))  # (the document's t starts at the first tick)
    return doc


def export(
    path: str | Path, out_dir: str | Path | None = None, name: str | None = None, manifest_dir: str | Path | None = None
) -> dict:
    """Write the tape's document into out_dir (default: the runs dir) and return {name, path, samples, kind, tracking, problems}. The tape is read once
    (a script's by RunLog.read_tape, without its camera frames: the document has none). `problems` is always [] here: write_doc refuses a
    document hwc.run/1 does not accept (ConfigError), and nothing is written then. The tape's manifest goes beside the tape (where the catalogue reads
    it), or into `manifest_dir`."""
    from host.tapes.runlog import RunLog  # lazy: defers cv2/numba

    p = Path(path)
    header = tape.header_of(str(p))
    kind = header.get("run_kind") or "legs-run"  # (a tape/0 file has no run_kind: a legs run)
    if kind not in KINDS:
        raise ValueError(f"run_kind {kind!r}: one of {list(KINDS)}")
    stem = name or str(header.get("name") or tapename.stem_of(p))
    rig = rig_of()
    label = header.get("label")
    label = f"tape {p.name}" if label is None else str(label)  # (an empty label stays empty)
    if kind == "legs-run":
        rec = tape.read(str(p))
        doc = legs_doc(rec, p, rig, stem, label)
    else:
        run, rec = RunLog.read_tape(p, frames=False)
        doc = script_doc(rec, run, p, rig, stem, label)
    out = Path(out_dir) if out_dir is not None else paths.runs_dir()
    out.mkdir(parents=True, exist_ok=True)
    written = write_doc(out, doc, rig)
    runbundle.write_manifest(
        p, written, doc, rec.end, None if manifest_dir is None else Path(manifest_dir), header=rec.header
    )
    return {
        "name": stem,
        "path": str(written),
        "samples": len(doc["t"]),
        "kind": kind,
        "tracking": doc["meta"].get("tracking"),
        "problems": [],
    }


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(prog="python -m host.served.tape_export", description=(__doc__ or "").splitlines()[0])
    ap.add_argument("tape", help="a tape file (.mcap, or .jsonl/.jsonl.gz from before MCAP)")
    ap.add_argument("-o", "--out", default=None, help="the runs dir to write into (default: the state's runs dir)")
    ap.add_argument("--name", default=None, help="the document's name (default: the tape's own)")
    a = ap.parse_args(argv)
    res = export(a.tape, a.out, a.name)
    print(
        f"{res['path']}: {res['kind']}, {res['samples']} samples, check: {'ok' if not res['problems'] else res['problems']}"
    )
    return 0 if not res["problems"] else 1


if __name__ == "__main__":
    sys.exit(main())
