"""The motion acceptance (16 §2 M7, C2): the 26 motions of the motion-control contract, run through host.client on any hub (sim, emu,
real). Per motion: the max crank error (encoders q against the commanded crank qTarget, deg), the lag (host/tapes/tapestat.py stat: the delay of
the readback behind the command, the one computation legsd and the real hub run; averaged over the legs that travel at least
MIN_TRAVEL_DEG), the first-step time (reported, not gated: the first command to the first 0.5 deg step, which is the move's ease-in), and
the peak crank speed (|qd|, deg/s). Each motion is compared with the legsd baseline pinned in accept_motions.json (felix ~/tmp/sp2/runs,
tools/accept_pin.py), by the same functions on both sides.

The sequence is the 14 legsd arrive poses, pinned in accept_motions.json; `python -m host.accept --write-motions` rebuilds the motions from it.
Poses are [x, y, z (mm), roll, pitch, yaw (deg)] from pose 0 (the host's convention: kin/crank.py pose_rotation, R = Rz·Ry·Rx).

Until M2 (a list of poses in one move) a sequence runs as successive moves, each waited for. Until M3 (`vmax`) a hub that does not take
`vmax` runs each waypoint at the ratio that emulates it: a dry run at speed 1 gives the waypoint's planned peak crank speed (M2a, the
per-leg peaks of host/planpeak.py), and the move runs at min(1, vmax / peak); the record says so (`label`, `ratios`)."""

from __future__ import annotations

import argparse
import json
import math
import time
from pathlib import Path

import numpy as np

from core import durable
from host.rate import FIRMWARE_HZ
from kin.crank import ZERO

DATA = Path(__file__).with_name("accept_motions.json")
SPEEDS = (60, 150, 200, 250)  # deg/s, the peak each motion is run at: a test grid (de89ea1d), not a derived limit; 250 is a test point
ROUNDTRIP = (  # the 85%-of-reach edge targets from home: 12 poses, each out and back
    ("x+62", [62, 0, 0, 0, 0, 0]), ("x-62", [-62, 0, 0, 0, 0, 0]), ("y+68", [0, 68, 0, 0, 0, 0]), ("y-54", [0, -54, 0, 0, 0, 0]),
    ("z+120", [0, 0, 120, 0, 0, 0]), ("z-19", [0, 0, -19, 0, 0, 0]), ("roll+33", [0, 0, 0, 33, 0, 0]), ("roll-33", [0, 0, 0, -33, 0, 0]),
    ("pitch+38", [0, 0, 0, 0, 38, 0]), ("pitch-38", [0, 0, 0, 0, -38, 0]), ("yaw+57", [0, 0, 0, 0, 0, 57]), ("yaw-57", [0, 0, 0, 0, 0, -57]),
)
STEP_DEG = 0.5  # the reported first-step time: the crank has moved this far from where it stood
STATUS_HZ = FIRMWARE_HZ  # the real machine's STATUS rate (host/link/wire.py: fixed in every state): its quantization is one step per side
LAG_SAMPLES = 2  # the lag tolerance: the baseline plus two host sample periods, one quantization step per side (16 §5)
MOVE_TIMEOUT = 60.0  # s a move may take to finish. Planned times at 60 deg/s (model): longest 4.23 s (yaw +-57 round trip), 14-point sequence
# 3.46 s. 60 s is 14 x the longest with no written source; a 1.5 x planned-time bound is unmeasured (the acceptance runner's elapsed is not on felix).


def motions(seq_poses, baseline: dict) -> list[dict]:
    """The 26 motions: 12 roundtrips × 2 speeds, and the pinned sequence (the 14 legsd poses) × 2 speeds. `waypoints`: the poses in order
    (a roundtrip is target, home). Each motion carries its kind's baseline: the legsd runs it is compared with."""
    out = [{"id": f"rt-{name}-{v}", "kind": "roundtrip", "vmax": v, "waypoints": [t, ZERO.tolist()]}
           for name, t in ROUNDTRIP for v in SPEEDS]
    out += [{"id": f"seq14-{v}", "kind": "sequence", "vmax": v, "waypoints": [list(p) for p in seq_poses]} for v in SPEEDS]
    for m in out:  # the numbers the motion is compared with (the provenance and notes stay at the file's top level)
        m["baseline"] = {k: v for k, v in baseline[m["kind"]].items() if k not in ("provenance", "note")}
    return out


def write_data(path: Path = DATA) -> None:
    """Rebuild the motions from the pinned sequence and baseline in the file (the pin itself is tools/accept_pin.py's)."""
    doc = load(path)
    doc["motions"] = motions(doc["sequence"]["poses"], doc["baseline"])
    durable.replace_file(path, (json.dumps(doc, indent=1) + "\n").encode())  # the pinned sequence and baseline: the record later runs are judged by


def load(path: Path = DATA) -> dict:
    return json.loads(path.read_text())


def lag_ms(t, cmd_deg, read_deg) -> tuple[float | None, list[int]]:
    """(lag ms, the legs it averages) of one run or motion: host/tapes/tapestat.py's stat (the same function legsd's engine and the real hub
    run), the mean of the per-leg delays over the legs whose own command is fast enough to identify a delay (their peak ≥ tapestat's
    MIN_PEAK, one encoder count per fine step: a leg that does not move that fast has no delay to find, whatever its travel).
    (None, []) when the run is slow or no leg qualifies."""
    from .tapes.tapestat import MIN_PEAK, stat  # the delay's one computation (host/tapes/tapestat.py)

    cmd, rd = np.asarray(cmd_deg, float), np.asarray(read_deg, float)
    tt = np.asarray(t, float)
    legs = [i for i in range(6) if np.abs(np.gradient(cmd[:, i], tt)).max() >= MIN_PEAK]
    st = stat(t, cmd, rd)
    legs = [i for i in legs if i in st.get("delay_legs", [])]  # (X47: the legs the stat's own rule lets count: a leg that barely moves has no delay)
    if not legs or st.get("slow") or "delay_leg_ms" not in st:
        return None, []
    return float(np.mean([st["delay_leg_ms"][i] for i in legs])), legs


def pin_max(per_run_max_deg) -> float:
    """The max_err pin of a group of runs (deg, unrounded): 1.5 x the 99th percentile of the runs' own max errors. The quantile keeps one
    outlier run from setting the bar; the factor is the margin over the group's spread. Derived from 66 provenance runs (52 roundtrip,
    14 sequence): per-run max error roundtrip median 0.63, p99 2.40, max 2.50 deg; sequence median 0.50, p99 0.65, max 0.65 deg. The
    max-of-the-rest rule false-alarmed 1/52 and 1/14 under leave-one-out; 1.5 x q99 gives 0/66 (tests/test_accept.py)."""
    return 1.5 * float(np.quantile(np.asarray(per_run_max_deg, float), 0.99))


def crank_error_deg(f: dict) -> float | None:
    """max over the six cranks of |q − qTarget| in deg (the encoders against the commanded crank), None while a crank is unknown."""
    h = f.get("host") or {}
    q, qt = h.get("q"), h.get("qTarget")
    if q is None or qt is None:
        return None
    return float(np.max(np.abs(np.asarray(q, float) - np.asarray(qt, float))) * 180 / math.pi)


def peak_dps(f: dict) -> float | None:
    qd = (f.get("host") or {}).get("qd")
    return None if qd is None else float(np.max(np.abs(np.asarray(qd, float))) * 180 / math.pi)


def period_ms(machine: str, t) -> tuple[float, str]:
    """The host sample period (ms) that sets the lag's quantization, and its source: the real machine's STATUS rate, else (the sim's and
    the emulator's frames) the median interval of the run's own samples."""
    if machine.startswith("real"):
        return 1000 / STATUS_HZ, f"STATUS {STATUS_HZ} Hz"
    return float(np.median(np.diff(np.asarray(t, float)))) * 1000, "measured frame interval"


def tolerance_ms(base_lag_ms: float, period: float) -> float:
    """The lag a motion may show: the legsd baseline plus LAG_SAMPLES host sample periods."""
    return base_lag_ms + LAG_SAMPLES * period


def verdict(max_err: float, lag: float | None, base: dict, tol: float) -> str:
    """pass: max error at or under the legsd baseline and lag at or under `tol` (lag None: no leg has an identifiable lag: fail)."""
    if lag is None:
        return "fail: no identifiable lag"
    return "pass" if max_err <= base["max_err_deg"] and lag <= tol else "fail"


def supports_vmax(hello: dict) -> bool:
    """Whether this hub's `move` takes `vmax` (M3): its verb table says so."""
    return any(v.get("type") == "move" and "vmax" in str(v.get("args", "")) for v in hello.get("verbs", []))


def hub_machine(hello: dict) -> str:
    """The hub's machine spec, "emu" or "real:<dev>": every hello names it (hostframe.identity), and the lag's sample period depends on it,
    so a hello without one is refused rather than read as a default machine."""
    machine = hello.get("machine")
    if not isinstance(machine, str) or not machine:
        raise RuntimeError(f"the hub's hello names no machine (keys: {sorted(hello)}): the lag's sample period cannot be chosen")
    return machine


def emulated_ratio(c, pose, vmax: float) -> float:
    """The `speed` that holds this waypoint's peak crank speed at vmax (deg/s) on a hub that takes no vmax: the dry run from where the hub
    stands gives the planned peak on its worst leg at speed 1, and the plan's T = Tmin / speed scales every leg's rate by speed."""
    planned = c.move(pose, 1.0, dry=True)
    if "peak_dps" not in planned:  # (no hub's dry plan reports it yet: host/planpeak.py was pruned as an orphan in 3417ee79)
        raise RuntimeError("this hub's dry move reports no per-leg peak_dps, so vmax cannot be emulated: run on a hub whose move takes vmax")
    peak = max(planned["peak_dps"])
    return 1.0 if peak <= vmax else vmax / peak


def run_motion(c, m: dict, speed: dict, emulate: float | None) -> dict:
    """Run one motion through `c` (host.client.Client): its waypoints in order, each move waited for. `speed` is the move's own
    (`{"vmax": V}` on a hub that takes it); `emulate` (a hub that does not: V in deg/s) runs each waypoint at emulated_ratio instead.
    The record: max_err_deg, step_ms (reported), peak_dps, and `samples` (t, commanded and read crank deg, for lag_ms); or `refused`
    (the server's words). Emulated: `ratios` (per waypoint) and `label`."""
    from .client import Refused  # the client only when a hub is driven

    seen = {"max": 0.0, "peak": 0.0, "step": None}
    samples: dict[str, list] = {"t": [], "cmd": [], "read": []}
    ratios: list[float] = []
    t0 = time.monotonic()

    def sample(f: dict) -> None:
        h = f.get("host") or {}
        if h.get("q") is not None and h.get("qTarget") is not None:
            samples["t"].append(time.monotonic())
            samples["read"].append((np.asarray(h["q"], float) * 180 / math.pi).tolist())
            samples["cmd"].append((np.asarray(h["qTarget"], float) * 180 / math.pi).tolist())

    for pose in m["waypoints"]:
        before_frame = c.frame(fresh=True)
        sample(before_frame)
        before = (before_frame.get("host") or {}).get("q")
        if emulate is None:
            step = speed
        else:
            ratios.append(round(emulated_ratio(c, pose, emulate), 4))
            step = {"speed": ratios[-1]}
        msg = {"type": "move", "target": pose, **step}
        mark = len(c.planned)
        try:
            c.command(msg, lambda mark=mark: len(c.planned) > mark, 5.0)
        except Refused as e:
            return {"id": m["id"], "refused": str(e)}
        t_cmd, moved = time.monotonic(), False
        while True:
            f = c.frame(fresh=True)
            sample(f)
            if (err := crank_error_deg(f)) is not None:
                seen["max"] = max(seen["max"], err)
            if (pk := peak_dps(f)) is not None:
                seen["peak"] = max(seen["peak"], pk)
            q = (f.get("host") or {}).get("q")
            if seen["step"] is None and q is not None and before is not None:
                if np.max(np.abs(np.asarray(q) - np.asarray(before))) * 180 / math.pi > STEP_DEG:
                    seen["step"] = (time.monotonic() - t_cmd) * 1000
            moved = moved or f.get("mode") == "move"
            if moved and f.get("mode") != "move":
                break
            if time.monotonic() - t_cmd > MOVE_TIMEOUT or (not moved and time.monotonic() - t_cmd > 2.0):
                return {"id": m["id"], "refused": "the move did not run (no move mode in the frames)" if not moved else "no end in time"}
    out = {"id": m["id"], "max_err_deg": round(seen["max"], 3),
           "step_ms": None if seen["step"] is None else round(seen["step"], 1),
           "peak_dps": round(seen["peak"], 1), "elapsed_s": round(time.monotonic() - t0, 2), "samples": samples}
    if emulate is not None:
        lo, hi = min(ratios), max(ratios)
        out["ratios"] = ratios
        out["label"] = f"vmax {emulate:g} emulated by ratio {lo:.4f}" + ("" if hi - lo < 1e-9 else f"..{hi:.4f}")
    return out


def run_all(url: str, ids: list[str] | None, data: dict) -> list[dict]:
    from .client import Client  # the hub is driven here only

    out = []
    c = Client(url)
    try:
        c.claim()
        hello = c.hello()
        machine = hub_machine(hello)
        for m in data["motions"]:
            if ids and m["id"] not in ids:
                continue
            base = data["baseline"][m["kind"]]
            takes = supports_vmax(hello)
            r = run_motion(c, m, {"vmax": m["vmax"]}, None if takes else float(m["vmax"]))
            if "samples" in r:
                s = r.pop("samples")
                lag, legs = lag_ms(s["t"], s["cmd"], s["read"]) if len(s["t"]) >= 20 else (None, [])
                r["lag_ms"] = None if lag is None else round(lag, 2)
                r["lag_legs"] = legs
                period, src = period_ms(machine, s["t"]) if len(s["t"]) >= 2 else (1000 / STATUS_HZ, f"STATUS {STATUS_HZ} Hz")
                tol = tolerance_ms(base["delay_ms"], period)
                r.update(period_ms=round(period, 3), period_src=src, tol_ms=round(tol, 2))
                r["verdict"] = verdict(r["max_err_deg"], lag, base, tol)
                r["baseline"] = {"max_err_deg": base["max_err_deg"], "lag_ms": base["delay_ms"]}
            out.append(r)
    finally:
        c.close()
    return out


def main(argv: list[str] | None = None) -> int:
    from .client.cli import hub_url

    ap = argparse.ArgumentParser(prog="python -m host.accept", description="the motion acceptance: 26 motions through host.client")
    ap.add_argument("--hub", default="dev", help="dev | sim | real | emu:<port> | URL (as host.client)")
    ap.add_argument("--only", nargs="*", help="motion ids to run (default: all 26)")
    ap.add_argument("--out", type=Path, default=None, help="write the records as JSON here")
    ap.add_argument("--write-motions", action="store_true", help="rebuild the motions from the pinned sequence and exit")
    ns = ap.parse_args(argv)
    if ns.write_motions:
        write_data()
        print(f"wrote {DATA}")
        return 0
    rows = run_all(hub_url(ns.hub), ns.only, load())
    for r in rows:
        print(json.dumps(r))
    if ns.out:
        durable.replace_file(ns.out, (json.dumps(rows, indent=1) + "\n").encode())  # a hardware run's verdicts: evidence, not reproducible
    return 0 if all(r.get("verdict") == "pass" for r in rows) else 1


if __name__ == "__main__":
    raise SystemExit(main())
