"""The replay fixture of the moving-gyro alarm (#1617): `rtcore/testdata/gyro_replay.json`, read by
`rtcore/crates/sp2-daemon/tests/gyro_replay.rs`.

One stretch of a REAL tape (its raw ESP lines and arrival times, each leg's reads as the engine saw them arrive) and the slips the test adds
to it: a crank slip happens downstream of the encoders, so only the gyro's stream changes. A slip's plate rate is injected here
(`slip_move`: the plate's rotation when the cranks turn without the encoders; a minimum-jerk step of the
given duration through the sensor's 41 Hz filter), in the plate's frame: the test turns it into counts with the inverse of the alarm's own mount.

    uv run python -m host.analysis.gyroreplay TAPE --rig RIG --start S --secs N --onsets T... --out rtcore/testdata/gyro_replay.json

RIG is the rig JSON the tape's run used: the tape's header names its sha256, and a build of that sha writes the file.

Times in the file are integer microseconds from the stretch's start (link time), crank angles integer microradians."""

from __future__ import annotations

import argparse
import hashlib
import json
import math
from pathlib import Path

import numpy as np
from scipy.signal import butter, sosfilt
from scipy.spatial.transform import Rotation

from host.cal import imudyn as D
from host.link import reads as rd
from host.sense import imumount as IM
from host.tapes import tape as _tape
from host.tapes.runlog import RunLog
from kin.crank import CrankIK

SLIP_DEG = 13.5  # three stage-2 teeth: the smallest slip the 5 deg plate threshold must catch (#1692)
DURATIONS_S = (0.01, 0.05, 0.1)
# (name, legs, signs): one leg each way and three legs of one sign
SLIPS = (
    ("single_leg0_plus", (0,), (1,)),
    ("single_leg3_minus", (3,), (-1,)),
    ("three_legs_same_sign", (0, 2, 4), (1, 1, 1)),
)
TAIL_S = 0.4  # how long after a slip's start its pulse is kept (the filter's ring-out)
DPS = 180.0 / math.pi
DLPF_HZ = (
    IM.RANGE.gyro_bw_hz
)  # the sensor's gyro filter in every recording (imu cfg 1 1 3): modelled as a 2nd-order Butterworth


def us(x) -> list:
    return [int(round(v * 1e6)) for v in np.atleast_1d(x)]


def reduced_rig(rig: dict) -> dict:
    """Only what `rtcore/crates/sp2-daemon/src/rig.rs` reads."""
    return {
        "platform": {"center": rig["platform"]["center"]},
        "legs": [
            {
                "joints": [{"point": lg["joints"][0]["point"], "dir": lg["joints"][0]["dir"]}],
                "lower": lg["lower"],
                "upper": lg["upper"],
                "mount": lg["mount"],
            }
            for lg in rig["legs"]
        ],
    }


def leg_reads(run: RunLog, leg: int, window: tuple[float, float], base: float) -> list:
    """(arrival, read time, crank angle) of the leg's reads that arrived inside `window`, as the engine takes them in: the angle is the host's."""
    trim = np.zeros(6) if run.trim is None else np.asarray(run.trim, float)
    keep = rd.fresh(run.stamp[:, leg], run.tol)
    arrive, t_read, q = run.tick_t[keep], run.read_t[keep, leg], run.read_q[keep, leg] + trim[leg]
    sel = (arrive >= window[0] - 0.2) & (arrive < window[1])
    return [[a, b, c] for a, b, c in zip(us(arrive[sel] - base), us(t_read[sel] - base), us(q[sel]), strict=True)]


def range_line_of(rec, aux: list[dict], end: float, name: str) -> str:
    """The gyro range answer in force: the last one in the tape up to `end`, else the one the tape's meta says the recording began in."""
    answers = [e["text"] for e in aux if str(e["text"]).startswith("ok imu accel=") and e["t"] <= end]
    line = answers[-1] if answers else str(_tape.run_meta(rec.header).get("imu_cfg") or "")
    if not line.startswith("ok imu accel="):
        raise SystemExit(f"{name}: no gyro range answer before the stretch")
    return line


def stretch(path: Path, start: float, secs: float) -> dict:
    run, rec = RunLog.read_tape(path, frames=False)
    t0 = float(run.tick_t[0]) + start
    base, end = t0 - 0.05, t0 + secs
    aux = [e for e in rec.events if e.get("type") == "aux"]
    lines = [e for e in aux if IM.parse(str(e["text"])) is not None and t0 <= e["t"] < end]
    return {
        "base": base,
        "range_line": range_line_of(rec, aux, end, path.name),
        "imu": [[us(e["t"] - base)[0], e["text"]] for e in lines],
        "reads": [leg_reads(run, leg, (t0, end), base) for leg in range(6)],
        "from_us": us(t0 - base)[0],
        "to_us": us(end - base)[0],
        "guess_t": (run.tick_t - base).tolist(),
        "guess_pose": run.setpoint.tolist(),
    }


def pose_at(ik: CrankIK, st: dict, t_us: int) -> np.ndarray:
    """The plate's pose the encoders say at `t_us`: the cranks interpolated between the reads, the host's setpoint of that tick the FK's start."""
    q = []
    for leg in st["reads"]:
        t = np.array([r[1] for r in leg], float)
        q.append(np.interp(t_us, t, [r[2] * 1e-6 for r in leg]))
    tick = int(np.searchsorted(st["guess_t"], t_us * 1e-6))
    return ik.forward(np.array(q), np.asarray(st["guess_pose"][min(tick, len(st["guess_pose"]) - 1)], float))


def slip_move(ik: CrankIK, pose: np.ndarray, legs: tuple, signs: tuple, deg: float) -> dict:
    """The plate's step when the cranks of `legs` turn by deg*sign without the encoders (the belts' teeth skip downstream of the motor shaft):
    the rotation (body frame, rad), the pose change (mm, deg). ValueError when the platform cannot close there."""
    q = ik.solve(pose)
    dq = np.zeros(6)
    dq[list(legs)] = np.radians(deg) * np.asarray(signs, float)
    pose1 = ik.forward(q + dq, pose)
    R0, R1 = D.rotations(np.array([pose, pose1]))
    rv = Rotation.from_matrix(R0.T @ R1).as_rotvec()
    return {"rotvec": rv, "dpose": pose1 - pose, "rot_deg": float(np.linalg.norm(rv) * DPS)}


def slip_profile(rv: np.ndarray, dur: float, t: np.ndarray) -> np.ndarray:
    """The plate's rate (rad/s, body frame) over `t` s after the slip begins: the rotation `rv` made in `dur` s on a minimum-jerk path (a smooth,
    one-piece step; the real shape is not measured)."""
    x = np.clip(t / dur, 0.0, 1.0)
    shape = np.where((t > 0) & (t < dur), 30 * x**2 * (1 - x) ** 2 / dur, 0.0)
    return shape[:, None] * rv[None, :]


def dlpf_sos():
    return butter(2, DLPF_HZ, fs=1000.0, output="sos")


def pulse(rv: np.ndarray, dur: float, t_imu: np.ndarray) -> np.ndarray:
    """(n, 3) rad/s at each IMU sample time after the slip's start: the slip through the sensor's filter."""
    tf = np.arange(0.0, TAIL_S + dur, 1e-3)
    y = sosfilt(dlpf_sos(), slip_profile(rv, dur, tf), axis=0)
    return np.column_stack([np.interp(t_imu, tf, y[:, j], right=0.0) for j in range(3)])


def slips(ik: CrankIK, st: dict, onsets_s: tuple[float, ...]) -> list[dict]:
    t_imu = np.array([r[0] for r in st["imu"]], float) * 1e-6
    out = []
    for name, legs, signs in SLIPS:
        for dur in DURATIONS_S:
            for on in onsets_s:
                t_on = st["from_us"] * 1e-6 + on
                pose = pose_at(ik, st, int(t_on * 1e6))
                mv = slip_move(ik, pose, legs, signs, SLIP_DEG)
                first = int(np.searchsorted(t_imu, t_on))
                after = t_imu[first:] - t_on
                after = after[after < TAIL_S + dur]
                rate = pulse(mv["rotvec"], dur, after)
                out.append(
                    {
                        "name": name,
                        "legs": list(legs),
                        "signs": list(signs),
                        "crank_deg": SLIP_DEG,
                        "dur_ms": int(round(dur * 1000)),
                        "onset_us": int(round(t_on * 1e6)),
                        "rot_deg": mv["rot_deg"],
                        "first_sample": first,
                        "rate_urad_s": [[int(round(v * 1e6)) for v in row] for row in rate],
                    }
                )
    return out


def main() -> None:
    ap = argparse.ArgumentParser(description=(__doc__ or "").split("\n\n")[0])
    ap.add_argument("tape", type=Path)
    ap.add_argument("--rig", type=Path, required=True)
    ap.add_argument("--start", type=float, required=True, help="s from the tape's first tick")
    ap.add_argument("--secs", type=float, required=True)
    ap.add_argument("--onsets", type=float, nargs="*", default=[], help="slip starts, s from the stretch's start")
    ap.add_argument("--out", type=Path, required=True)
    a = ap.parse_args()
    rig = json.loads(a.rig.read_text())
    ik = CrankIK(rig)
    st = stretch(a.tape, a.start, a.secs)
    doc = {
        "_": "gyro-replay/1: a stretch of a REAL tape for the moving-gyro alarm (#1617), made by host/analysis/gyroreplay.py; times are integer us from the stretch's start (link time)",
        "source": {
            "tape": a.tape.name.removesuffix(".tape.mcap"),
            "sha256": hashlib.sha256(a.tape.read_bytes()).hexdigest(),
            "start_s": a.start,
            "secs": a.secs,
        },
        "rig": reduced_rig(rig),
        "range_line": st["range_line"],
        "from_us": st["from_us"],
        "to_us": st["to_us"],
        "imu": st["imu"],
        "reads": st["reads"],
        "slips": slips(ik, st, tuple(a.onsets)),
    }
    a.out.write_text(json.dumps(doc, separators=(",", ":")) + "\n")
    print(a.out, a.out.stat().st_size, "bytes", len(doc["imu"]), "samples", len(doc["slips"]), "slips")


if __name__ == "__main__":
    main()
