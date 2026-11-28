"""ident/boardcal.py on a synthetic camd recording: a plate turned by hand through 20 still poses about pose 0 (drives off),
the legs' encoders wrong by whole turns and fractions, the camera off its CAD place, the board on its backing. The stills are
found in the frame stream, and the cranks' zero, the camera and the board come back with nothing trusted."""

import json
import math

import numpy as np
import pytest

from balance.camera import Camera
from balance.kin import CrankIK
from ident import boardcal as BC
from ident import boardhome as BH
from ident.boardfit import lens
from ident.extrinsics import moved
from host.crankrig.crankmap import q_th, th_q
from ident.marker import pixels
from vision.backing import hidden
from vision.intrinsics import Intrinsics
from vision.target import Target, nominal, placed


def _theta(i: int, q_deg: float) -> float:
    """The host's crank angle -> legsd's theta: the inverse of host.crankrig.crankmap.th_q."""
    return 16 - q_deg if i % 2 == 0 else 16 + q_deg


def _recording(rig, seed, n_poses=20, cam_turn=0.0):
    """(rows as camd writes them, hidden z rad, pinhole intrinsics): each pose held 1 s at 25 Hz, a frame mid-move between."""
    rng = np.random.default_rng(seed)
    cam0, ik, t = Camera(rig), CrankIK(rig), Target()
    d = np.r_[rng.normal(0, 1.7, 3), rng.normal(0, 0.6, 3) + [0, 0, cam_turn], rng.normal(0, 0.3, 2), rng.normal(0, 0.2), rng.normal(0, 0.003)]
    cam = moved(lens(cam0, t, True), [*d[:6], 0.0])
    L = placed(nominal(t, cam0.plate_top, cam0.plate_t), d[6:])
    ids = np.flatnonzero(~hidden(rig, L))
    z = np.radians(rng.normal(0, 1.5, 6)) + np.array([0, 1, 0, 0, -2, 0]) * BH.TURN
    K = np.array([[cam0.f, 0, cam0.w / 2], [0, cam0.f, cam0.h / 2], [0, 0, 1]])
    intr = Intrinsics(K, np.zeros(5), (cam0.w, cam0.h), 0.0, 0)
    rows, tt = [], 0.0
    for _ in range(n_poses):
        pose = np.r_[rng.uniform(-8, 8, 2), rng.uniform(-5, 12), rng.uniform(-3, 3, 2), rng.uniform(-5, 5)]
        theta = np.array([_theta(i, math.degrees(q)) for i, q in enumerate(ik.solve(pose) - z)])
        for _ in range(25):
            px = pixels(pose, cam, L[ids]) + rng.normal(0, 0.15, (len(ids), 2))
            rows.append({"t": tt, "theta": (theta + rng.normal(0, 0.005, 6)).tolist(), "ids": ids.tolist(), "px": px.tolist()})
            tt += 0.04
        moving = pose + rng.normal(0, 2, 6)  # a frame mid-move: never part of a still
        rows.append({"t": tt + 0.25, "theta": (theta + 3).tolist(), "ids": ids.tolist(), "px": pixels(moving, cam, L[ids]).tolist()})
        tt += 0.5
    return rows, z, intr


def test_selfcal_finds_the_zero_with_nothing_trusted(rig_json, tmp_path):
    rows, z, intr = _recording(rig_json, 0)
    (tmp_path / "rows.jsonl").write_text("\n".join(json.dumps(r) for r in rows))
    sts = BC.stills(BC.rows_q(BC.load(tmp_path)))
    assert len(sts) == 20 and all(s.frames == 25 for s in sts)
    p, cov, rms, per = BC.selfcal(Camera(rig_json), CrankIK(rig_json), Target(), sts, intr)
    err = np.degrees(p[10:] - z)
    assert np.abs(err).max() < 0.1, err  # deg, whole turns included
    assert rms < 0.1 and max(per) < 0.15, (rms, per)  # px: the median of 25 frames at 0.15 px
    assert np.all(np.degrees(np.sqrt(np.diag(cov)[10:])) < 0.05)


def test_selfcal_takes_the_cameras_turn_not_a_3_fold_twin(rig_json):
    # felix (plate1): the camera turned −120° about its axis. A start with the turn in the board went to the twin turned by
    # 120° (board yaw 241°, the legs' zeros moved round by two): the start gives the camera the turn, the board none.
    rows, z, intr = _recording(rig_json, 1, cam_turn=-120.0)
    p, _, rms, _ = BC.selfcal(Camera(rig_json), CrankIK(rig_json), Target(), BC.stills(BC.rows_q(rows)), intr)
    assert np.abs(np.degrees(p[10:] - z)).max() < 0.1 and rms < 0.1 and abs(p[8]) < 1


def test_the_zero_commands_carry_legsd_sign():
    cmds = BC.zero_commands(np.array([1.0, 1.0, 0, 0, 0, 0]), np.full(6, 16.0))
    assert cmds[0] == "lg zero 0 15.000" and cmds[1] == "lg zero 1 17.000"  # even legs: theta = 16 − q; odd: 16 + q


def test_camd_logs_rows_and_never_overwrites(tmp_path, monkeypatch):
    """camd reads no legs' status (04 P1.8: the legs daemon is retired); its rows carry the grab's wall time, and ident/boardcal.retime
    gives each the legs' angles from the host's run ticks."""
    import threading

    from vision import camd

    monkeypatch.setattr(camd, "OUT", tmp_path / "board")

    class Src:
        info = {"size": [1280, 960], "fourcc": "MJPG", "fps": 120.0}

        def read(self):
            threading.Event().wait()  # a live camera with no frames
            return None

        def close(self):
            pass

    d = camd.Camd(lambda p: Src(), Target())  # type: ignore[arg-type]
    with pytest.raises(camd.BadRequest):
        d.record("a b", "plate", 1)
    with pytest.raises(camd.BadRequest):
        d.record("x", "video", 1)
    assert d.record("r1", "plate", 60)["ok"]
    with pytest.raises(camd.Busy):
        d.record("r2", "plate", 60)  # one at a time
    d._log(np.zeros((960, 1280), np.uint8), 1.0, np.array([3, 4]), np.array([[1.0, 2.0], [3.0, 4.0]]))
    assert d.stop()["ok"]
    row = json.loads((tmp_path / "board/r1/rows.jsonl").read_text())
    assert "theta" not in row and row["ids"] == [3, 4] and row["img"] == "000000.png" and "wall" in row
    with pytest.raises(camd.Busy):
        d.record("r1", "plate", 60)  # recordings are never overwritten


def test_retime_takes_theta_from_the_ticks_inside_a_run(tmp_path):
    f = tmp_path / "run.jsonl"
    f.write_text("\n".join(json.dumps(r) for r in [{"kind": "header", "wall": 0.0}] + [
        {"kind": "tick", "wall": 100 + 0.005 * k, "theta_read": [16 + 0.01 * k] * 6} for k in range(201)]))
    rows = BC.retime([{"wall": 100.5025, "theta": [9] * 6}, {"wall": 99.0, "theta": [9] * 6}, {"theta": [9] * 6}], *BC.ticks([f]))
    assert abs(rows[0]["theta"][0] - 17.005) < 1e-9 and "theta" not in rows[1] and "theta" not in rows[2]


def test_the_run_plan_starts_and_ends_at_pose_0_within_legsd_rules(rig_json):
    from ident import boardrun as BR

    P = BR.design(0.5)
    th = BR.thetas(CrankIK(rig_json), P)
    assert np.allclose(th[0], 16) and np.allclose(th[-1], 16) and len({tuple(p) for p in P[1:-1].round(6)}) == len(P) - 2
    seg = BR.segment(th[0] + 0.3, th[1:5])
    assert np.allclose(seg[0], th[0] + 0.3) and np.allclose(seg[-int(BR.HOLD_S / BR.DT):], th[4])  # from where it stands; held
    assert np.abs(np.diff(seg, axis=0)).max() / BR.DT < BR.PEAK_SOFT and seg.min() > 0


def test_still_q_from_theta_matches_legs_limits():
    th = [9.0, 81.5, 30.0, 70.0, 16.0, 0.0]
    row = BC.rows_q([{"t": 0.0, "theta": th, "ids": [], "px": []}])[0]
    assert np.allclose(row["q"], np.radians([th_q(i, t) for i, t in enumerate(th)]))
    assert all(abs(q_th(i, math.degrees(q)) - t) < 1e-9 for i, (q, t) in enumerate(zip(row["q"], th)))
    hub = {"t": 0.0, "q": [0.1] * 6, "ids": [], "px": []}
    assert BC.rows_q([hub])[0]["q"] == [0.1] * 6  # the hub's rows carry q already: passed through
