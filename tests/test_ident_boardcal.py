"""host/calrun/boardcal.py on a synthetic camd recording: a plate turned by hand through 20 still poses about pose 0 (drives off),
the legs' encoders wrong by whole turns and fractions, the camera off its CAD place, the calibration plate on the moving plate. The stills are
found in the frame stream, and the cranks' zero, the camera and the board come back with nothing trusted."""

import json
import math

import numpy as np
import pytest

from hw.camera import Camera
from kin.crank import CrankIK
from host.calrun import boardcal as BC
from host.cal import boardhome as BH
from host.sense.geometry import lens
from host.sense.geometry import moved
from host.rules.rigmap import to_crank, to_target
from host.sense.marker import BOARD, pixels
from vision.intrinsics import Intrinsics
from vision.target import nominal, placed


def _theta(i: int, q_deg: float) -> float:
    """The host's crank angle -> legsd's theta: the inverse of host.rules.rigmap.to_crank."""
    return 16 - q_deg if i % 2 == 0 else 16 + q_deg


def _recording(rig, seed, n_poses=20, cam_turn=0.0):
    """(rows as camd writes them, hidden z rad, pinhole intrinsics): each pose held 1 s at 25 Hz, a frame mid-move between."""
    rng = np.random.default_rng(seed)
    cam0, ik, t = Camera(rig), CrankIK(rig), BOARD
    d = np.r_[
        rng.normal(0, 1.7, 3),
        rng.normal(0, 0.6, 3) + [0, 0, cam_turn],
        rng.normal(0, 0.3, 2),
        rng.normal(0, 0.2),
        rng.normal(0, 0.003),
    ]
    cam = moved(lens(cam0, t, True), [*d[:6], 0.0])
    L = placed(nominal(t, cam0.plate_top, cam0.plate_t), d[6:])
    seen = np.array([cam0.in_image(u) for u in pixels(np.zeros(6), cam, L)])
    ids = np.flatnonzero(t.usable() & seen)  # the printed corners in the image at pose 0
    z = np.radians(rng.normal(0, 1.5, 6)) + np.array([0, 1, 0, 0, -2, 0]) * BH.TURN
    K = cam0.K
    intr = Intrinsics(K, np.zeros(5), (cam0.w, cam0.h), 0.0, 0)
    rows, tt = [], 0.0
    for _ in range(n_poses):
        pose = np.r_[rng.uniform(-8, 8, 2), rng.uniform(-5, 12), rng.uniform(-3, 3, 2), rng.uniform(-5, 5)]
        theta = np.array([_theta(i, math.degrees(q)) for i, q in enumerate(ik.solve(pose) - z)])
        for _ in range(25):
            px = pixels(pose, cam, L[ids]) + rng.normal(0, 0.15, (len(ids), 2))
            rows.append(
                {"t": tt, "theta": (theta + rng.normal(0, 0.005, 6)).tolist(), "ids": ids.tolist(), "px": px.tolist()}
            )
            tt += 0.04
        moving = pose + rng.normal(0, 2, 6)  # a frame mid-move: never part of a still
        rows.append(
            {
                "t": tt + 0.25,
                "theta": (theta + 3).tolist(),
                "ids": ids.tolist(),
                "px": pixels(moving, cam, L[ids]).tolist(),
            }
        )
        tt += 0.5
    return rows, z, intr


def test_selfcal_finds_the_zero_with_nothing_trusted(rig_json, tmp_path):
    rows, z, intr = _recording(rig_json, 0)
    (tmp_path / "rows.jsonl").write_text("\n".join(json.dumps(r) for r in rows))
    sts = BC.stills(BC.rows_q(BC.load(tmp_path)))
    assert len(sts) == 20 and all(s.frames == 25 for s in sts)
    p, cov, rms, per = BC.selfcal(Camera(rig_json), CrankIK(rig_json), BOARD, sts, intr)
    err = np.degrees(p[10:] - z)
    assert np.abs(err).max() < 0.1, err  # deg, whole turns included
    assert rms < 0.1 and max(per) < 0.15, (rms, per)  # px: the median of 25 frames at 0.15 px
    assert np.all(np.degrees(np.sqrt(np.diag(cov)[10:])) < 0.05)


def test_selfcal_takes_the_cameras_turn_not_a_3_fold_twin(rig_json):
    # felix (plate1): the camera turned −120° about its axis. A start with the turn in the board went to the twin turned by
    # 120° (board yaw 241°, the legs' zeros moved round by two): the start gives the camera the turn, the board none.
    rows, z, intr = _recording(rig_json, 1, cam_turn=-120.0)
    p, _, rms, _ = BC.selfcal(Camera(rig_json), CrankIK(rig_json), BOARD, BC.stills(BC.rows_q(rows)), intr)
    assert np.abs(np.degrees(p[10:] - z)).max() < 0.1 and rms < 0.1 and abs(p[8]) < 1


def test_camd_logs_rows_and_never_overwrites(tmp_path, monkeypatch):
    """camd reads no legs' status (the legs daemon is retired); its rows carry the grab's wall time, and ident/boardcal.retime
    gives each the legs' angles from the host's run ticks."""
    import threading

    from vision import camd

    monkeypatch.setattr(camd, "OUT", tmp_path / "board")

    class Src:
        info = {"size": [1280, 960], "fourcc": "MJPG", "fps": 120.0}

        def read(self, want=None):
            threading.Event().wait()  # a live camera with no frames
            return None

        def close(self):
            pass

    d = camd.Camd(lambda p: Src(), BOARD)  # type: ignore[arg-type]  # Src is a test stand-in for Source (duck-typed)
    with pytest.raises(camd.BadRequest):
        d.record("a b", "plate", 1)
    with pytest.raises(camd.BadRequest):
        d.record("x", "film", 1)
    assert d.record("r1", "plate", 60)["ok"]
    with pytest.raises(camd.Busy):
        d.record("r2", "plate", 60)  # one at a time
    d.log_frame(np.zeros((960, 1280), np.uint8), 1.0, np.array([3, 4]), np.array([[1.0, 2.0], [3.0, 4.0]]))
    assert d.stop()["ok"]
    row = json.loads((tmp_path / "board/r1/rows.jsonl").read_text())
    assert "theta" not in row and row["ids"] == [3, 4] and row["img"] == "000000.png" and "wall" in row
    with pytest.raises(camd.Busy):
        d.record("r1", "plate", 60)  # recordings are never overwritten


def test_retime_takes_theta_from_the_ticks_inside_a_run(tmp_path):
    f = tmp_path / "run.jsonl"
    f.write_text(
        "\n".join(
            json.dumps(r)
            for r in [{"kind": "header", "wall": 0.0}]
            + [{"kind": "tick", "wall": 100 + 0.005 * k, "theta_read": [16 + 0.01 * k] * 6} for k in range(201)]
        )
    )
    rows = BC.retime(
        [{"wall": 100.5025, "theta": [9] * 6}, {"wall": 99.0, "theta": [9] * 6}, {"theta": [9] * 6}], *BC.ticks([f])
    )
    assert abs(rows[0]["theta"][0] - 17.005) < 1e-9 and "theta" not in rows[1] and "theta" not in rows[2]


def test_the_run_plan_starts_and_ends_at_pose_0_within_legsd_rules(rig_json):
    from host.calrun import boardrun as BR

    P = BR.design(0.5)
    th = BR.thetas(CrankIK(rig_json), P)
    assert (
        np.allclose(th[0], 16) and np.allclose(th[-1], 16) and len({tuple(p) for p in P[1:-1].round(6)}) == len(P) - 2
    )
    seg = BR.segment(th[0] + 0.3, th[1:5])
    assert np.allclose(seg[0], th[0] + 0.3) and np.allclose(
        seg[-int(BR.HOLD_S / BR.BOARD_DT) :], th[4]
    )  # from where it stands; held
    assert np.abs(np.diff(seg, axis=0)).max() / BR.BOARD_DT < BR.PEAK_SOFT and seg.min() > 0


def _store_with_lens(tmp_path, intr):
    from host.cal.calstore import CalStore
    from host.cal import boardstore as BS

    calib = tmp_path / "calibration.json"
    CalStore(calib, fullsync=False).update(
        BS.ACTOR["lens"],
        "lens",
        lambda d: BS.set_lens(d, BS.lens_section(intr, "test", "t"), {"status": "done"}),
        create=True,
    )
    return calib


def test_selfcal_writes_the_zero_proposal_through_the_store(rig_json, tmp_path):
    from host.cal.calstore import CalStore

    rows, z, intr = _recording(rig_json, 0)
    rec = tmp_path / "plate1"
    rec.mkdir()
    (rec / "rows.jsonl").write_text("\n".join(json.dumps(r) for r in rows))
    calib = _store_with_lens(tmp_path, intr)
    BC.main(["selfcal", str(rec), "--calib", str(calib)])
    doc = CalStore(calib).read()
    prop = doc["board"]["zero_proposal"]
    assert np.abs(np.degrees(prop["z_rad"]) - np.degrees(z)).max() < 0.1  # the hidden zeros, with nothing trusted
    assert doc["steps"]["board"]["status"] == "done" and doc["board"]["selfcal"]["twin_suspect"] is False
    assert sorted(p.name for p in rec.iterdir()) == ["rows.jsonl"]  # nothing written beside the recording any more


def test_no_stills_exits_2_and_names_the_held_legs(tmp_path):
    rec = tmp_path / "empty"
    rec.mkdir()
    (rec / "rows.jsonl").write_text("")
    calib = _store_with_lens(tmp_path, Intrinsics(np.eye(3), np.zeros(5), (1280, 960), 0.2, 40, True))
    with pytest.raises(SystemExit) as e:
        BC.main(["selfcal", str(rec), "--calib", str(calib)])
    assert e.value.code == 2


def test_selfcal_without_a_lens_says_so(tmp_path):
    rec = tmp_path / "r"
    rec.mkdir()
    (rec / "rows.jsonl").write_text("")
    with pytest.raises(SystemExit, match="no lens"):
        BC.main(["selfcal", str(rec), "--calib", str(tmp_path / "missing.json")])


def test_still_q_from_theta_matches_legs_limits():
    th = [9.0, 81.5, 30.0, 70.0, 16.0, 0.0]
    row = BC.rows_q([{"t": 0.0, "theta": th, "ids": [], "px": []}])[0]
    assert np.allclose(row["q"], np.radians(to_crank("crank", th)))
    assert np.allclose(to_target("crank", np.degrees(row["q"])), th, atol=1e-9)
    hub = {"t": 0.0, "q": [0.1] * 6, "ids": [], "px": []}
    assert BC.rows_q([hub])[0]["q"] == [0.1] * 6  # the hub's rows carry q already: passed through


def test_selfcal_reports_its_iteration_budget_monotone_and_ends_at_one(rig_json):
    """The fit's progress (the job's PROGRESS lines) is the Gauss-Newton loop's own count: each step reports the share of the budget used,
    never back, and the fit is reported over (1.0) whether it converged early or ran out."""
    rows, _, intr = _recording(rig_json, 1)
    seen: list[tuple[str, float]] = []
    BC.selfcal(
        Camera(rig_json),
        CrankIK(rig_json),
        BOARD,
        BC.stills(BC.rows_q(rows)),
        intr,
        iters=12,
        report=lambda stage, f: seen.append((stage, f)),
    )
    fs = [f for _, f in seen]
    assert len(fs) >= 2 and fs[0] < 1.0 and fs == sorted(fs) and fs[-1] == 1.0, fs  # (a loop report, then the end)
    assert {s for s, _ in seen} == {"selfcal"}
    assert all(0 < f <= 1.0 for f in fs)
