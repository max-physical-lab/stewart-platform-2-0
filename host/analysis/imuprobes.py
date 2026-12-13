"""#434: how far the IMU probe's prediction is from the machine at chosen poses. At each pose every leg takes the zero check's probe (take-up, step:
host/calrun/imuturn.py) by certified moves, with a still of the plate IMU before and after the step; the measured change of gravity is compared
with the change the model (the calibration's geometry, else CAD) predicts. No calibration is written. Run it again once a geometry is accepted.

    SP2_STATE_DIR=~/sp2-state uv run python -m host.analysis.imuprobes NAME [--hub real] [--plan]   # measure (~12 min for the 8 corners)
    SP2_STATE_DIR=~/sp2-state uv run python -m host.analysis.imuprobes NAME --report                  # residual per probe and per pose

Out: <state>/imu/<name>/: header.json (the store, the poses), imu.jsonl (the ESP's lines), clock.jsonl, probes.jsonl (one probe per line)."""

from __future__ import annotations

import argparse
import itertools
import json
import math
import time
from dataclasses import astuple

import numpy as np

from core import paths
from core.rig import rig_of
from host.cal import geomstore as GS
from host.cal import imucal
from host.calrun import imuturn as T
from host.calrun.calreads import store
from host.sense import imumount as IM

from host.analysis.geomrec import _go, _power, release
from host.analysis.imurec import SETTLE, STREAM_HZ, Tap, esp, read_still

CORNERS = tuple((0.0, 0.0, z, r, p, 0.0) for z in (28.0, 36.0) for r, p in itertools.product((-5.0, 5.0), repeat=2))  # #434: the rest region's corners


def probe_poses(ik, pose, leg: int) -> tuple[int, list[np.ndarray]] | None:
    """(direction, [pose after the take-up, pose after the step]) of the leg's probe from `pose`; the first direction whose poses close."""
    q = ik.solve(pose)
    for d in (1, -1):
        try:
            out = []
            for deg in (T.TAKEUP_DEG, T.TAKEUP_DEG + T.PROBE_DEG):
                a = q.copy()
                a[leg] += d * math.radians(deg)
                out.append(ik.forward(a, np.array(pose, float)))
            return d, out
        except ValueError:
            continue
    return None


def _still(c) -> dict:
    time.sleep(SETTLE)
    m0 = time.monotonic()
    st = read_still(c)
    return {**st, "mono0": m0, "mono1": time.monotonic()}


def measure(c, ik, out, log=print) -> str:
    """Every corner, every leg; a probe the motion space refuses is skipped and said. -> how it ended."""
    with out.open("a") as fh:
        for i, pose in enumerate(CORNERS):
            for leg in range(6):
                got = probe_poses(ik, pose, leg)
                if got is None:
                    log(json.dumps({"pose": i, "leg": leg, "skip": "no direction closes"}))
                    continue
                d, (a, b) = got
                try:
                    for target in (a, b, pose):
                        c.move([float(x) for x in target], dry=True)
                except Exception as e:  # noqa: BLE001 the space's refusal of a probe pose: said, the others are measured
                    log(json.dumps({"pose": i, "leg": leg, "skip": f"{e}"[:200]}))
                    continue
                _go(c, pose)
                _go(c, a)
                before = _still(c)
                _go(c, b)
                after = _still(c)
                _go(c, pose)
                if _power(c).get("state") != "on":
                    return f"stopped: power {json.dumps(_power(c))} at pose {i} leg {leg}"
                fh.write(json.dumps({"pose": i, "target": list(pose), "leg": leg, "d": d, "before": before, "after": after}) + "\n")
                fh.flush()
                log(json.dumps({"pose": i, "leg": leg}))
    return "done"


def report(d) -> dict:
    """Per probe: the misfit (deg, the gain fitted as the zero check fits it) of the measured change against the commanded prediction and
    against the one from the angles read; per pose the probes' combined misfit, what the check's D_OK_DEG limits."""
    hdr = json.loads((d / "header.json").read_text())
    ik, axes = GS.ik(hdr["store"], rig_of()), imucal.of(hdr["store"])
    lines = [json.loads(x) for x in (d / "imu.jsonl").read_text().splitlines()]

    def gravity(still):
        return T.mean_gravity([ln["text"] for ln in lines if still["mono0"] <= ln["mono"] <= still["mono1"]], axes)

    rows = []
    for p in (json.loads(x) for x in (d / "probes.jsonl").read_text().splitlines()):
        df = gravity(p["after"]) - gravity(p["before"])
        read = T.vertical(ik, np.array(p["after"]["q"]), axes) - T.vertical(ik, np.array(p["before"]["q"]), axes)
        cmd = T.change(ik, ik.solve(p["target"]), p["leg"], p["d"], axes)
        deg = {k: math.degrees(math.sqrt(T._misfit(v, df))) for k, v in (("commanded", cmd), ("read", read))}
        rows.append({"pose": p["pose"], "leg": p["leg"], "d": p["d"], "df": df.tolist(), **{f"{k}_deg": round(v, 4) for k, v in deg.items()}})
    per_pose = {
        i: {k: round(math.sqrt(sum(r[k] ** 2 for r in rows if r["pose"] == i)), 4) for k in ("commanded_deg", "read_deg")}
        for i in sorted({r["pose"] for r in rows})
    }
    return {"probes": rows, "per_pose": per_pose}


def main() -> None:
    ap = argparse.ArgumentParser(description=(__doc__ or "").split("\n\n")[0])
    ap.add_argument("name")
    ap.add_argument("--hub", default="real")
    ap.add_argument("--plan", action="store_true", help="the poses and probe directions only (moves nothing)")
    ap.add_argument("--report", action="store_true", help="analyse a measured NAME")
    a = ap.parse_args()
    d = paths.imu_dir(a.name)
    if a.report:
        print(json.dumps(report(d)))
        return
    record = store().read()
    ik = GS.ik(record, rig_of())
    if a.plan:
        print(json.dumps([{"pose": i, "leg": leg, "d": (probe_poses(ik, p, leg) or (None,))[0]} for i, p in enumerate(CORNERS) for leg in range(6)]))
        return
    from host.client.api import Client  # lazy: defers aiohttp
    from host.client.cli import hub_url  # lazy: defers aiohttp

    d.mkdir(parents=True)
    c = Client(hub_url(a.hub), who="imuprobes")
    c.claim()
    head = {"store": record, "poses": CORNERS, "range": astuple(IM.RANGE), "rate": STREAM_HZ, "id": esp(c, "imu id"), "cfg": esp(c, IM.RANGE.command)}
    (d / "header.json").write_text(json.dumps(head, indent=1))
    ended = "stopped: did not start"
    try:
        with Tap(c, d) as tap:
            esp(c, f"imu {STREAM_HZ}")
            c.power("enable", timeout=20)
            time.sleep(1.0)
            ended = measure(c, ik, d / "probes.jsonl", lambda s: print(s, flush=True))
            if ended == "done":
                _go(c, np.zeros(6))
                time.sleep(1.0)
                release(c)
        ended += f"; tap: {tap.n} lines" + (f", its last error {tap.err}" if tap.err else "")
    finally:
        try:
            esp(c, "imu 0")
        finally:
            if not ended.startswith("done"):
                c.power("stop", timeout=10)
    print(json.dumps({"ended": ended, "dir": str(d)}))


if __name__ == "__main__":
    main()
