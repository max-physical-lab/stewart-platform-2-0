"""host/analysis/imuana.py analyse, end to end on files as host/analysis/imurec.py writes them: a known truth (host/emu/imusim.py) as the
ESP's lines in counts (wrapped stamps, arrivals on the tap's monotonic clock), the link clock's samples, a tape whose legs read at their
own times (each crank quantised to its encoder's step, its G474 stamp off by θ), and holds with their encoder angles. What it recovers
is the truth's."""

from __future__ import annotations

import json

import numpy as np
import pytest
from scipy.spatial.transform import Rotation

from core.rig import rig_of
from host.analysis import imuana
from host.emu import imusim as S
from host.sense import imumount as IM
from host.tapes import tape
from host.tapes.runlog import Health, RunLog
from host.tapes.tapeout import write_run
from kin.crank import CrankIK

OFF, THETA = 1000.0, 5.0  # s: link − the tap's monotonic; G474 − link
STEP = np.radians(360 / 16384 / 16)  # rad: a crank's encoder step (14 bits on the motor, 16:1)
SECS = 40.0


def _tape(path, ik, secs: float, seed: int):
    """Each leg read every 10 ms at its own phase; a tick every 5 ms carries each leg's latest read."""
    tf = np.arange(0, secs, 2e-4)
    pf = S.trajectory(tf, seed=seed)
    tick = np.arange(0.05, secs - 0.05, 0.005)
    stamp, read_q = np.zeros((tick.size, 6)), np.zeros((tick.size, 6))
    for leg in range(6):
        tr = np.arange(0.0016 * leg, secs, 0.01)
        at = np.column_stack([np.interp(tr, tf, pf[:, j]) for j in range(6)])
        q = np.array([ik.solve(p)[leg] for p in at])
        q = np.round(q / STEP) * STEP
        i = np.searchsorted(tr, tick, side="right") - 1
        stamp[:, leg], read_q[:, leg] = tr[i] + THETA, q[i]
    run = RunLog(
        tick,
        read_q,
        np.zeros((tick.size, 6)),
        stamp,
        np.full(tick.size, THETA),
        read_q,
        np.zeros(0),
        [],
        Health.absent(),
    )
    write_run(
        path,
        tape.header("script", channels={}, machine="emu", scale=None, hz=200.0),
        run,
        trim=None,
        loop=None,
        ended="done",
    )
    return tf, pf


def _line(f, w, stamp, cfg: IM.Range) -> str:
    a = np.clip(np.round(f / cfg.g_per_count), -32768, 32767).astype(int)
    g = np.clip(np.round(w / cfg.rad_per_count), -32768, 32767).astype(int)
    return f"imu {a[0]} {a[1]} {a[2]} {g[0]} {g[1]} {g[2]} 1200 {int(round(stamp * 1e5)) % 10000000:07d}"


@pytest.fixture(scope="module")
def record(tmp_path_factory):
    d = tmp_path_factory.mktemp("imu")
    rig, mount, cfg = rig_of(), IM.plate_frame(), IM.Range(1, 1, 2)
    A = IM.candidates(mount)[0] @ Rotation.from_rotvec(np.radians([1.5, -2.0, 1.0])).as_matrix()
    truth = S.Truth(A=A, r=mount.r + np.array([3.0, -2.0, 4.0]))
    ik = CrankIK(rig)
    tf, pf = _tape(d / "m0.tape.mcap", ik, SECS, seed=2)
    rec = S.record(truth, secs=SECS, seed=2)  # (the same trajectory: imusim's seed is the trajectory's)
    mono = rec["arrive"] - OFF
    (d / "imu.jsonl").write_text(
        "\n".join(
            json.dumps(
                {
                    "seq": i % 65536,
                    "mono": float(mono[i]),
                    "text": _line(rec["f"][i], rec["w"][i], rec["stamp"][i], cfg),
                }
            )
            for i in range(len(mono))
        )
    )
    (d / "clock.jsonl").write_text(
        "\n".join(
            json.dumps({"mono": m, "t": m + OFF - 0.002 * (k % 3)}) for k, m in enumerate(np.arange(1.0, SECS, 0.5))
        )
    )
    (d / "motions.jsonl").write_text(json.dumps({"i": 0, "tape": str(d / "m0.tape.mcap")}))
    holds = []
    for k, a in enumerate(np.arange(0.0, SECS, 10.0)):  # (imusim's holds: the first 2 s of each 10)
        pose = np.array([np.interp(a + 1.0, tf, pf[:, j]) for j in range(6)])
        holds.append(
            {"k": k, "q": ik.solve(pose).tolist(), "mono0": a + 0.4 - OFF, "mono1": a + 1.6 - OFF}
        )  # (host/analysis/imurec.py: the hold's span)
    (d / "holds.jsonl").write_text("\n".join(map(json.dumps, holds)))
    (d / "header.json").write_text(
        json.dumps({"store": {}, "range": [1, 1, 2], "cfg": ["ok imu accel=4g gyro=500dps dlpf=2"]})
    )
    return truth, imuana.analyse(d)


def test_the_files_give_the_gyros_lag_mount_and_bias(record):
    truth, doc = record
    g = doc["gyro"]["per_motion"][0]
    assert g["corr"] > 0.999
    assert g["tau_ms"] == pytest.approx((truth.lag + 0.002) * 1e3, abs=0.5)
    assert np.degrees(imuana.D.angle(np.array(doc["gyro"]["A"]), truth.A)) < 0.1
    assert np.array(g["bias_dps"]) == pytest.approx(np.degrees(truth.bg), abs=0.03)
    assert doc["gyro"]["vs_cad_deg"] == pytest.approx(
        np.degrees(imuana.D.angle(truth.A, IM.candidates(IM.plate_frame())[0])), abs=0.1
    )


def test_the_files_give_level_sensitivity_and_the_lever_arm(record):
    truth, doc = record
    assert doc["holds"] == 4
    assert np.array(doc["static"]["level_deg"]) == pytest.approx(np.degrees(truth.level), abs=0.1)
    assert np.array(doc["static"]["k"]) == pytest.approx(truth.ka, abs=0.02)
    assert np.array(doc["lever"]["r_mm"]) == pytest.approx(truth.r, abs=3.0)
    assert doc["static"]["tilt_vs_camera_deg"] == [None] * 4  # (no corners in these stills)
