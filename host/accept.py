"""The motion acceptance (16 §2 M7, C2): the 26 motions of the motion-control contract, run through host.client on any hub (sim, emu,
real). Per motion: the max crank error (encoders q against the commanded crank qTarget, deg), the response delay (from the move's command to
the first frame whose crank moved 0.5 deg from where it stood), and the peak crank speed (|qd|, deg/s). Each motion is compared with the
legsd baseline pinned in accept_motions.json (felix ~/tmp/sp2/runs: max error and median delay of the run files).

The motions live in accept_motions.json, written from `motions()` (`python -m host.accept --write-motions`); a test keeps them equal.
Poses are [x, y, z (mm), roll, pitch, yaw (deg)] from pose 0 (the host's convention: balance/kin.py pose_rotation, R = Rz·Ry·Rx).

Until M2 (a list of poses in one move) a sequence runs as successive moves, each waited for. Until M3 (`vmax`) a motion's speed in deg/s
is refused on a hub that does not take `vmax`: `--ratio S` runs it at the old `speed` ratio instead, labelled as such."""

from __future__ import annotations

import argparse
import json
import math
import time
from pathlib import Path

import numpy as np

DATA = Path(__file__).with_name("accept_motions.json")
HOME = [0.0] * 6
FRAME = "pose 0 (the host's home): [x, y, z mm; roll, pitch, yaw deg]; a roundtrip is waypoints [target, home]"
SPEEDS = (60, 250)  # deg/s, the crank's peak ceiling each motion is run at (M3's vmax)
ROUNDTRIP = (  # the 85%-of-reach edge targets from home: 12 poses, each out and back
    ("x+62", [62, 0, 0, 0, 0, 0]), ("x-62", [-62, 0, 0, 0, 0, 0]), ("y+68", [0, 68, 0, 0, 0, 0]), ("y-54", [0, -54, 0, 0, 0, 0]),
    ("z+120", [0, 0, 120, 0, 0, 0]), ("z-19", [0, 0, -19, 0, 0, 0]), ("roll+33", [0, 0, 0, 33, 0, 0]), ("roll-33", [0, 0, 0, -33, 0, 0]),
    ("pitch+38", [0, 0, 0, 0, 38, 0]), ("pitch-38", [0, 0, 0, 0, -38, 0]), ("yaw+57", [0, 0, 0, 0, 0, 57]), ("yaw-57", [0, 0, 0, 0, 0, -57]),
)
TILTS = ((20.0, 0.0), (-20.0, 0.0), (0.0, 20.0), (0.0, -20.0))  # (roll, pitch) deg: the four 20° tilts of the sequence
NORMAL_MM = 15.0  # each tilt is also pushed this far along the plate normal
DELAY_DEG = 0.5  # the crank has moved this far from where it stood when the delay ends
MOVE_TIMEOUT = 60.0  # s a move may take to finish (the longest roundtrip at 60 deg/s is ~3 s)


def normal(roll: float, pitch: float) -> np.ndarray:
    """The plate normal after a tilt (yaw 0): R·e_z of R = Rz(0)·Ry(pitch)·Rx(roll) (balance/kin.py pose_rotation)."""
    r, p = math.radians(roll), math.radians(pitch)
    return np.array([math.sin(p) * math.cos(r), -math.sin(r), math.cos(p) * math.cos(r)])


def sequence() -> list[list[float]]:
    """The 14 waypoints of the tilt+normal sequence: home, then per tilt [the tilt, the tilt + 15 mm along its normal, the tilt], then home."""
    pts = [list(HOME)]
    for roll, pitch in TILTS:
        tilt = [0.0, 0.0, 0.0, roll, pitch, 0.0]
        along = (normal(roll, pitch) * NORMAL_MM).tolist()
        pts += [tilt, [*along, roll, pitch, 0.0], tilt]
    pts.append(list(HOME))
    return [[round(v, 6) for v in p] for p in pts]


def motions() -> list[dict]:
    """The 26 motions: 12 roundtrips × 2 speeds, the sequence × 2 speeds. `waypoints`: the poses in order (a roundtrip is target, home)."""
    out = [{"id": f"rt-{name}-{v}", "kind": "roundtrip", "vmax": v, "waypoints": [t, list(HOME)]}
           for name, t in ROUNDTRIP for v in SPEEDS]
    out += [{"id": f"seq14-{v}", "kind": "sequence", "vmax": v, "waypoints": sequence()} for v in SPEEDS]
    for m in out:  # self-describing: each motion carries its baseline (the legsd run it is compared with)
        m["baseline"] = BASELINE[m["kind"]]
    return out


BASELINE = {  # felix ~/tmp/sp2/runs: the legsd run files (crank level, the same error and delay definitions as below)
    "roundtrip": {"max_err_deg": 2.707, "delay_ms": 13.57, "n_runs": 52, "worst_run": "run-20261129-112717",
                  "note": "worst max error of 52 roundtrip runs; median delay of the 52"},
    "sequence": {"max_err_deg": 1.637, "delay_ms": 13.41, "n_runs": 14, "worst_run": "run-20261129-120000",
                 "note": "worst max error of the 14 arrive runs (the 14 waypoints); median delay of the 14"},
}


def write_data(path: Path = DATA) -> None:
    doc = {"frame": FRAME, "units": {"waypoints": "[x, y, z mm; roll, pitch, yaw deg] from pose 0", "vmax": "deg/s, crank peak", "max_err_deg": "deg", "delay_ms": "ms"}, "baseline": BASELINE, "speeds_deg_s": list(SPEEDS), "motions": motions()}
    path.write_text(json.dumps(doc, indent=1) + "\n")


def load(path: Path = DATA) -> dict:
    return json.loads(path.read_text())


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


def verdict(max_err: float, delay: float | None, base: dict) -> str:
    """pass: max error and delay at or under the legsd baseline (delay None: the motion never moved 0.5 deg: fail)."""
    if delay is None:
        return "fail: never moved"
    return "pass" if max_err <= base["max_err_deg"] and delay <= base["delay_ms"] else "fail"


def supports_vmax(hello: dict) -> bool:
    """Whether this hub's `move` takes `vmax` (M3): its verb table says so."""
    return any(v.get("type") == "move" and "vmax" in str(v.get("args", "")) for v in hello.get("verbs", []))


def run_motion(c, m: dict, speed: dict, ratio: float | None) -> dict:
    """Run one motion through `c` (host.client.Client): its waypoints in order, each move waited for. The record: max_err_deg,
    delay_ms (from the first command to the crank's first 0.5 deg step), peak_dps; or `refused` (the server's words)."""
    from .client import Refused  # noqa: PLC0415 — the client only when a hub is driven

    seen = {"max": 0.0, "peak": 0.0, "delay": None}
    t0 = time.monotonic()
    for pose in m["waypoints"]:
        before = (c.frame(fresh=True).get("host") or {}).get("q")
        msg = {"type": "move", "target": pose, **(speed if ratio is None else {"speed": ratio})}
        mark = len(c.planned)
        try:
            c.command(msg, lambda mark=mark: len(c.planned) > mark, 5.0)
        except Refused as e:
            return {"id": m["id"], "refused": str(e)}
        t_cmd, moved = time.monotonic(), False
        while True:
            f = c.frame(fresh=True)
            if (err := crank_error_deg(f)) is not None:
                seen["max"] = max(seen["max"], err)
            if (pk := peak_dps(f)) is not None:
                seen["peak"] = max(seen["peak"], pk)
            q = (f.get("host") or {}).get("q")
            if seen["delay"] is None and q is not None and before is not None:
                if np.max(np.abs(np.asarray(q) - np.asarray(before))) * 180 / math.pi > DELAY_DEG:
                    seen["delay"] = (time.monotonic() - t_cmd) * 1000
            moved = moved or f.get("mode") == "move"
            if moved and f.get("mode") != "move":
                break
            if time.monotonic() - t_cmd > MOVE_TIMEOUT or (not moved and time.monotonic() - t_cmd > 2.0):
                return {"id": m["id"], "refused": "the move did not run (no move mode in the frames)" if not moved else "no end in time"}
    return {"id": m["id"], "max_err_deg": round(seen["max"], 3), "delay_ms": None if seen["delay"] is None else round(seen["delay"], 1),
            "peak_dps": round(seen["peak"], 1), "elapsed_s": round(time.monotonic() - t0, 2)}


def run_all(url: str, ids: list[str] | None, ratio: float | None, data: dict) -> list[dict]:
    from .client import Client  # noqa: PLC0415 — the hub is driven here only

    out = []
    c = Client(url)
    try:
        c.claim()
        hello = c.hello()
        for m in data["motions"]:
            if ids and m["id"] not in ids:
                continue
            base = data["baseline"][m["kind"]]
            if ratio is None and not supports_vmax(hello):
                out.append({"id": m["id"], "refused": "this hub's move takes no vmax (M3): run with --ratio S for the old speed ratio"})
                continue
            r = run_motion(c, m, {"vmax": m["vmax"]}, ratio)
            if "max_err_deg" in r:
                r["verdict"] = verdict(r["max_err_deg"], r["delay_ms"], base)
                r["baseline"] = {"max_err_deg": base["max_err_deg"], "delay_ms": base["delay_ms"]}
            out.append(r)
    finally:
        c.close()
    return out


def main(argv: list[str] | None = None) -> int:
    from .client.cli import hub_url  # noqa: PLC0415

    ap = argparse.ArgumentParser(prog="python -m host.accept", description="the motion acceptance: 26 motions through host.client")
    ap.add_argument("--hub", default="dev", help="dev | sim | real | emu:<port> | URL (as host.client)")
    ap.add_argument("--only", nargs="*", help="motion ids to run (default: all 26)")
    ap.add_argument("--ratio", type=float, default=None, help="run at the old speed ratio (before M3) instead of vmax")
    ap.add_argument("--out", type=Path, default=None, help="write the records as JSON here")
    ap.add_argument("--write-motions", action="store_true", help="write accept_motions.json from motions() and exit")
    ns = ap.parse_args(argv)
    if ns.write_motions:
        write_data()
        print(f"wrote {DATA}")
        return 0
    rows = run_all(hub_url(ns.hub), ns.only, ns.ratio, load())
    for r in rows:
        print(json.dumps(r))
    if ns.out:
        ns.out.write_text(json.dumps(rows, indent=1) + "\n")
    return 0 if all(r.get("verdict") == "pass" for r in rows) else 1


if __name__ == "__main__":
    raise SystemExit(main())
