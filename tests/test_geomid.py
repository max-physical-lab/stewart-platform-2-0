"""The geometric identification's record and fit (host/analysis/geomrec.py, geomfit.py, geomstore.py): the poses are approached from below on
every crank and are in view; the tags hold out the asked share; the store's sections give back the board and legs they were made from; a
record of a hidden rig (camera, lens, legs, board placement off) fitted gives the camera-implied cranks on the held-out stills, and is
written to the store only once the record has ended. The model fitted: CAD's legs, each crank's zero, each drive's backlash (kin/lash.py)."""

import json

import numpy as np
import pytest

from host.cal import geomfit as GF
from host.analysis import geomrec as GR
from host.cal.geomsolve import BOX_HI, BOX_LO
from host.cal import geomstore as GS
from host.emu import geomread
from host.cal import geomsolve as ID
from host.cal.calstore import CalStore
from host.sense.board import VisionBoard
from host.sense.lens import Lens
from kin import lash as LA
from kin import mech as MK
from kin.crank import CrankIK
from hw.camera import Camera
from vision.target import Target


def _board(rig_json):
    cam = Camera(rig_json)
    return VisionBoard(rig_json, Target(), Lens(np.array([[cam.f, 0, cam.cx], [0, cam.f, cam.cy], [0, 0, 1.0]]), np.zeros(5)))


def test_approach_turns_every_crank_up_into_the_pose(rig_json):
    ik = CrankIK(rig_json)
    for p in (GR.home_pose().tolist(), [12, -8, 40, 5, -6, 10]):
        q = ik.reach(np.array(p, float))[0]
        q_pre = ik.reach(GR.approach(ik, p))[0]
        assert np.allclose(np.degrees(q - q_pre), GR.APPROACH_DEG, atol=1e-6)


def test_tags_hold_out_the_share_spread_through_the_run():
    done, seq = {}, []
    while (t := GR.tag(done, 40, 16)) is not None:
        done[t] = done.get(t, 0) + 1
        seq.append(t)
    assert done == {"train": 40, "test": 16}
    assert "test" in seq[:5] and "test" in seq[-5:]  # (spread, not all at one end)


def test_design_keeps_poses_in_view_and_in_reach(rig_json):
    vb, ik = _board(rig_json), CrankIK(rig_json)
    P = GR.design(vb, vb.zeros(), ik, 10, seed=2, reversed_min=0)
    assert P.shape == (10, 6) and ((P >= BOX_LO) & (P <= BOX_HI)).all()
    for p in P:
        assert GR.seen_corners(vb, vb.zeros(), p) >= round(GR.MIN_SEEN * vb.target.usable().sum())


def test_store_sections_give_back_the_board_and_legs(rig_json):
    vb = _board(rig_json)
    rng = np.random.default_rng(0)
    p = {"lens": np.zeros(9), "camera": rng.normal(0, 1, 6), "map": rng.normal(0, 0.2, 3 * vb.n), "place": rng.normal(0, 1, 3)}
    d = rng.normal(0, 0.1, 66)
    doc = GS.sections(vb, p, d, {"accepted": True})
    doc = json.loads(json.dumps(doc))  # (as the store keeps it)
    vb2, p2 = GS.board(doc, rig_json)
    assert vb2.target == vb.target and np.allclose(vb2.lens0.K, vb.lens0.K)
    for k in ("camera", "map", "place"):
        assert np.allclose(p2[k], p[k])
    assert np.allclose(geomread.legs(doc), d) and geomread.accepted(doc) and geomread.lash(doc) is None
    beta = np.radians(rng.uniform(0.5, 2.5, 6))
    doc = json.loads(json.dumps(GS.sections(vb, p, d, {"accepted": True}, beta)))
    assert (got := geomread.lash(doc)) is not None and np.allclose(got, beta)
    doc[geomread.MECH]["lash_band"] = 3.0  # fitted with another band: refused, not read as this code's
    with pytest.raises(ValueError, match="lash_band"):
        geomread.lash(doc)


def test_design_sees_every_legs_load_reversed_and_none_at_its_change(rig_json):
    """A backlash is told from a zero only by stills on both of its sides; where the side changes, where it rests is not repeatable."""
    vb, ik = _board(rig_json), CrankIK(rig_json)
    P = GR.design(vb, vb.zeros(), ik, 40, seed=3, reversed_min=4)
    L = np.array([LA.load(ik, p) for p in P])
    assert (np.abs(L) >= GR.CLEAR_LOAD).all()
    assert ((np.sign(L) != np.sign(LA.load(ik, GR.home_pose()))).sum(0) >= 4).all()


def _record(vb, ik0, truth, n_train, n_test, seed, reversed_min=0, rho=None):
    """Rows of a record of the hidden rig `truth`; the test stills every k-th (spread through it, as host/analysis/geomrec.py tag)."""
    ikT, rng = MK.identified(ik0, truth), np.random.default_rng(seed)
    P = GR.design(vb, truth["board"], ikT, n_train + n_test, seed=seed, min_corners=40, reversed_min=reversed_min, rho=rho)
    every = (n_train + n_test) // max(n_test, 1)
    rows = []
    for k, p in enumerate(P):
        ids = np.arange(0, vb.n, 2)
        raw = vb.predict(p, truth["board"], ids)
        ok = (raw[:, 0] > 20) & (raw[:, 0] < vb.cam0.w - 20) & (raw[:, 1] > 20) & (raw[:, 1] < vb.cam0.h - 20)
        q = ikT.reach(p)[0]
        rows.append(
            {
                "k": k,
                "tag": "test" if n_test and k % every == every - 1 and k // every < n_test else "train",
                "q": q.tolist(),
                "ids": ids[ok].tolist(),
                "pose": p.tolist(),
                "px": (raw[ok] + rng.normal(0, 0.05, (int(ok.sum()), 2))).tolist(),
            }
        )
    return rows


@pytest.mark.slow
def test_a_record_of_a_hidden_rig_is_fitted_and_judged_held_out(rig_json, tmp_path):
    vb, ik0 = _board(rig_json), CrankIK(rig_json)
    rng = np.random.default_rng(5)
    truth = {
        "board": {
            "lens": np.array([0.004, 0.004, 4, -3, 0.02, -0.01, 0, 0, 0.0]),
            "camera": rng.normal(0, [1, 1, 1, 0.3, 0.3, 0.3]),
            "map": np.zeros(3 * vb.n),
            "place": rng.normal(0, [1, 1, 0.5]),
        },
        "legs": np.zeros(66),
        "lash": np.radians(rng.uniform(0.5, 2.5, 6)),
    }  # CAD's legs, zeros off, each drive's backlash
    truth["legs"][5 :: MK.NL] = np.radians(rng.uniform(-3, 3, 6))
    doc = {"rev": 1, **GS.sections(vb, vb.zeros(), np.zeros(66), {})}  # the store's start: CAD, the nominal camera and lens
    doc = json.loads(json.dumps(doc))
    rows = _record(vb, ik0, truth, 36, 8, seed=7, reversed_min=6) + _record(vb, ik0, truth, 0, 8, seed=8, rho=0.75)  # (and a region's)
    res = GF.fit(doc, rig_json, rows, max_nfev=40, log=lambda s: None)
    assert res["before"]["crank_deg"][2] > 1.0, res["before"]  # the hidden rig is far from CAD
    assert min(res["held"]["lash_seen"]) >= GF.LASH_SEEN_MIN, res["held"]  # (the record saw every backlash from both sides)
    assert res["held"]["tip_mm"][1] < 0.1 and res["region"]["rho"] is not None and res["accepted"], (res["held"], res["region"])
    assert np.allclose(np.degrees(res["lash"]), np.degrees(truth["lash"]), atol=0.05), (np.degrees(res["lash"]), np.degrees(truth["lash"]))
    # only an ended record is written: the sections go in as a new rev that the store gives back
    path = tmp_path / "calibration.json"
    path.write_text(json.dumps(doc))
    store = CalStore(path, fullsync=False)
    f = res["fit"]
    secs = GS.sections(res["vb"], f.values["board"], res["legs"], {"accepted": res["accepted"]}, res["lash"])
    rev = GS.write(store, secs, "test").get("rev")
    back = store.read()
    assert rev == 2 and np.allclose(geomread.legs(back), res["legs"]) and (lb := geomread.lash(back)) is not None and np.allclose(lb, res["lash"])


def test_load_reads_the_rows_and_whether_the_record_ended(tmp_path):
    d = tmp_path / "r1"
    d.mkdir()
    head = {"rev": 3, "zero": [0] * 6, "turns": [1] * 6}
    (d / "stills.jsonl").write_text(json.dumps({"header": head}) + "\n" + json.dumps({"k": 0, "tag": "train"}) + "\n")
    heads, rows, ended = GF.load([d])
    assert heads == [head] and not ended
    assert rows == [{"k": 0, "tag": "train", "rec": "r1", "rev": 3, "enc": ((0,) * 6, (1,) * 6)}]  # (enc: the frame frames() keys the rows by)
    (d / "link.json").write_text("{}")
    assert GF.load([d])[2]


def test_a_line_being_written_is_not_read(tmp_path):
    d = tmp_path / "r2"
    d.mkdir()
    (d / "stills.jsonl").write_text(json.dumps({"header": {}}) + "\n" + json.dumps({"k": 0, "tag": "train"}) + "\n" + '{"k": 1, "ta')
    assert [r["k"] for r in GF.load([d])[1]] == [0]


def test_a_regions_record_has_its_poses_within_rho_of_home(rig_json):
    vb, ik = _board(rig_json), CrankIK(rig_json)
    P = GR.design(vb, vb.zeros(), ik, 12, seed=4, reversed_min=0, rho=0.5)
    d = GF.spread(P)
    assert (d <= 0.5 + 1e-12).all() and d.min() < 0.25 and ((P >= BOX_LO) & (P <= BOX_HI)).all()  # (every distance up to rho)


def _views(poses, tip):
    n = len(poses)
    return {
        "pose": np.asarray(poses, float),
        "crank_deg": np.full((n, 6), 0.1),
        "tip_mm": np.asarray(tip, float).reshape(n, -1) * np.ones(6),
        "plate_mm": np.zeros((n, 1)),
        "plate_deg": np.zeros((n, 1)),
    }


def test_the_region_is_the_largest_rho_within_the_ball_and_keeps_clear_of_a_loads_change(rig_json):
    from space.error import ERR

    ik0, home = CrankIK(rig_json), GR.home_pose()
    rng = np.random.default_rng(0)
    near, far = [], []
    while len(near) < GF.REGION_MIN_N or len(far) < GF.REGION_MIN_N:  # (poses at 0.2 and 0.7 of the box, every load clear)
        u = rng.uniform(-1, 1, 6)
        for k, out in ((0.2, near), (0.7, far)):
            p = home + k * GF.HALF * u / np.abs(u).max()
            if len(out) < GF.REGION_MIN_N and np.abs(LA.load(ik0, p)).min() >= GF.REGION_LOAD:
                out.append(p)
    v = _views(near + far, [0.5] * len(near) + [ERR["e"] + 1] * len(far))
    reg = GF.region(ik0, v)
    assert reg["rho"] == 0.5 and reg["cards"]["0.25"]["n"] == reg["cards"]["0.5"]["n"] == GF.REGION_MIN_N, reg  # (0.75 takes the far ones in)
    assert reg["cards"]["0.75"]["tip_mm"][1] > ERR["e"]
    assert GF.region(ik0, _views(near[:-1], [0.5] * (len(near) - 1)))["rho"] is None  # too few stills: no region
    # a still where a leg's load is at its change (the backlash's side not told) is not in any region
    lo = [p for p in home + GF.HALF * rng.uniform(-1, 1, (4000, 6)) if np.abs(LA.load(ik0, p)).min() < 1.0][: GF.REGION_MIN_N]
    assert len(lo) == GF.REGION_MIN_N and GF.region(ik0, _views(lo, [0.1] * len(lo)))["cards"]["1.0"]["n"] == 0


def test_verdict_is_a_region_within_the_ball_and_each_backlash_seen():
    card, lash = {"n": 5, "tip_mm": [0.3, 2.0, 3.0], "lash_seen": [5] * 6}, np.ones(6)
    reg = {"rho": 0.5, "cards": {"0.5": {"n": 6, "tip_mm": [0.2, 1.0, 1.2]}}}
    assert GF.verdict(card, lash, reg) == (True, [])  # (the full box's p95 past the ball: outside the region, Vision Follow's)
    none = {"rho": None, "cards": {"0.5": {"n": 6, "tip_mm": [0.2, 2.0, 2.2]}, "0.25": {"n": 0}}}
    ok, why = GF.verdict(card, lash, none)
    assert not ok and "no region" in why[0] and "0.25: n 0" in why[0]
    assert not GF.verdict(card, np.r_[1, 1, GF.LASH_MAX + 0.1, 1, 1, 1], reg)[0]
    assert not GF.verdict(card, np.r_[1, 1, float("nan"), 1, 1, 1], reg)[0]
    assert not GF.verdict(card, np.r_[1, 1, -0.5, 1, 1, 1], reg)[0]  # (a dead band has no negative width)
    assert GF.verdict({"n": 0, "lash_seen": [5] * 6}, lash, reg) == (False, ["no held-out stills"])
    assert not GF.verdict({**card, "lash_seen": [5, 5, 1, 5, 5, 5]}, lash, reg)[0]  # leg 2's backlash never seen from its other side


def test_a_fit_stopped_on_the_evaluation_cap_is_not_accepted():
    """#903: rev 2009 was written from a fit that hit max_nfev (status 0). Every other gate passing, the cap still refuses it."""
    card, lash = {"n": 5, "tip_mm": [0.3, 2.0, 3.0], "lash_seen": [5] * 6}, np.ones(6)
    reg = {"rho": 0.5, "cards": {"0.5": {"n": 6, "tip_mm": [0.2, 1.0, 1.2]}}}
    assert GF.verdict(card, lash, reg, status=2) == (True, [])  # (a tolerance stop: the verdict stands)
    assert GF.verdict(card, lash, reg) == (True, [])  # (no status given: as before)
    ok, why = GF.verdict(card, lash, reg, status=0)
    assert not ok and why[0].startswith("not converged")


def test_a_move_refused_for_the_moment_is_asked_again(monkeypatch):
    from host.client.api import Refused

    monkeypatch.setattr(GR.time, "sleep", lambda s: None)
    calls = []

    class C:
        def move(self, pose, speed):
            calls.append(pose)
            if len(calls) < 3:
                raise Refused("not run: the machine moved while it was certified", re="move")
            return {"T": 0.0}

        def frame(self, fresh, timeout):
            return {"host": {"move": None}}

    GR._go(C(), np.zeros(6))
    assert len(calls) == 3
    calls.clear()

    class D(C):
        def move(self, pose, speed):
            calls.append(pose)
            raise Refused("the target is outside the motion space (z)", re="move")

    with pytest.raises(Refused):
        GR._go(D(), np.zeros(6))
    assert len(calls) == 1  # (the space's refusal is the pose's: not asked again)


def test_only_the_spaces_refusal_skips_a_pose():
    from host.client.api import Refused

    assert GR._space_refusal(Refused("the target is outside the motion space (z)", re="move"))
    assert not GR._space_refusal(Refused("still moving: Stop it, or wait for it to end", re="move"))
    assert not GR._space_refusal(OSError("host unreachable"))


@pytest.mark.slow
def test_the_judge_on_an_accepted_fit_is_the_fits_own_crank_error(rig_json):
    """host/cal/geomjudge.py GeomModel.crank_error = camera_cranks − q (the same quantity the fit judged held out), and the vision
    companion takes it only when the store's fit is accepted (host/camera/visionwork.py model_kind)."""
    from host.camera.visionwork import model_kind
    from host.cal.geomjudge import GeomModel

    vb, ik0 = _board(rig_json), CrankIK(rig_json)
    rng = np.random.default_rng(2)
    p = {"lens": np.zeros(9), "camera": rng.normal(0, [1, 1, 1, 0.3, 0.3, 0.3]), "map": np.zeros(3 * vb.n), "place": rng.normal(0, [1, 1, 0.5])}
    d = rng.normal(0, np.tile([0.3, 0.3, 0.3, np.radians(0.3), np.radians(0.3), np.radians(1), 0.2, 0.3, 0.3, 0.3, 0.3], 6))
    beta = np.radians([1.0, 2.0, 0.5, 1.5, 0.8, 2.2])
    doc = json.loads(json.dumps(GS.sections(vb, p, d, {"accepted": False}, beta)))
    assert model_kind(doc) is None
    with pytest.raises(ValueError):
        GeomModel(doc, rig_json)
    doc[geomread.FIT]["accepted"] = True
    assert model_kind(doc) == "geom"
    m = GeomModel(doc, rig_json)
    prob = ID.Problem({"board": vb}, {"board": p, ID.MECH: {"legs": d, "lash": beta}}, [], ik0)
    for r in _record(vb, ik0, {"board": p, "legs": d, "lash": beta}, 3, 0, seed=4):
        q = np.asarray(r["q"]) + np.radians([0.3, -0.2, 0.1, 0, 0.4, -0.1])  # encoders off by a known amount
        e, rms = m.crank_error(q, np.asarray(r["ids"]), np.asarray(r["px"]))
        s = GF.still({**r, "q": q.tolist()})
        want = np.degrees(ID.camera_cranks(prob, prob.values, "board", s.obs["board"]) - q)
        assert np.allclose(e, want, atol=2e-3) and rms < 0.3, (e, want, rms)
        assert np.allclose(e, [-0.3, 0.2, -0.1, 0, -0.4, 0.1], atol=0.05), e


def test_the_identified_ik_reads_encoder_angles(rig_json):
    """kin/mech.py ik_of: a zero z alone shifts IK by −z and FK takes encoder angles (q + z is CAD's crank)."""
    ik0, rng = CrankIK(rig_json), np.random.default_rng(5)
    d = np.zeros((6, MK.NL))
    d[:, 5] = np.radians(rng.uniform(-12, 12, 6))
    ik = MK.ik_of(ik0, d)
    for p in ([0, 0, 40, 0, 0, 0], [10, -15, 55, 5, -4, 12]):
        q0, q = ik0.reach(np.array(p, float))[0], ik.reach(np.array(p, float))[0]
        assert np.allclose(np.angle(np.exp(1j * (q - q0 + d[:, 5]))), 0, atol=1e-12)
        assert np.allclose(ik.forward(q, guess=np.array([0, 0, 40, 0, 0, 0.0])), p, atol=1e-8)


def test_the_hub_drives_the_accepted_identification_and_reports_its_distance_from_cad(rig_json, tmp_path):
    """host/rules/applied.py: a store's accepted identification (a flat store, the hubs') is the host's IK from the session's start
    (host/session/host.py use_ik); not accepted: CAD's. host/cal/geomfit.py cad_dev: the joints' distance from CAD's against the error ball."""
    from host.rules.applied import Applied
    from host.cal.geomfit import cad_dev
    from host.session.host import Host

    vb, ik0 = _board(rig_json), CrankIK(rig_json)
    rng = np.random.default_rng(3)
    p = {"lens": np.zeros(9), "camera": np.zeros(6), "map": np.zeros(3 * vb.n), "place": np.zeros(3)}
    d = rng.normal(0, np.tile([0.3, 0.3, 0.3, np.radians(0.3), np.radians(0.3), np.radians(2), 0.2, 0.3, 0.3, 0.3, 0.3], 6))
    path = tmp_path / "calibration.json"
    beta = np.radians([1.0, 2.0, 0.5, 1.5, 0.8, 2.2])
    doc = {"rev": 1, "zero": [0.0] * 6, **GS.sections(vb, p, d, {"accepted": False}, beta)}
    path.write_text(json.dumps(doc))
    assert Applied.load(path).legs_ik(rig_json) is None
    doc[geomread.FIT]["accepted"] = True
    path.write_text(json.dumps(doc))
    ap = Applied.load(path)
    host = Host(rig_json)
    host.use_ik(ap.legs_ik(rig_json))
    pose = np.array([5.0, -8.0, 50.0, 3.0, -2.0, 6.0])
    assert np.allclose(host.ik.reach(pose)[0], MK.ik_of(ik0, d).reach(pose)[0], atol=1e-12)  # (the backlash: the trim's, test_lash.py)
    assert host.lash is not None and np.allclose(host.lash.beta, beta)
    assert "identified" in ap.describe()
    poses = [pose, np.array([0.0, 0, 40, 0, 0, 0])]
    assert cad_dev(ik0, ik0, poses)["max_mm"] == 0.0
    far = np.zeros((6, MK.NL))
    far[2, 0] = 2.0  # leg 2's pivot 2 mm off: past the 1.5 mm ball
    c = cad_dev(ik0, MK.ik_of(ik0, far), poses)
    assert c["recertify"] and c["leg_max_mm"][2] >= 2.0 and max(c["leg_max_mm"][i] for i in (0, 1, 3, 4, 5)) == 0.0


def test_the_anchor_puts_the_camera_back_on_the_mechanism(rig_json):
    """host/cal/geomanchor.py: a camera off by a few mm and a fraction of a degree is re-fitted to where the encoders' FK puts the plate."""
    from host.cal.geomanchor import differences, refit

    vb, ik0 = _board(rig_json), CrankIK(rig_json)
    truth = {"board": {**vb.zeros(), "camera": np.array([0.4, -0.6, 0.3, 0.2, -0.1, 0.15])}, "legs": np.zeros(66), "lash": np.zeros(6)}
    stills = [GF.still(r) for r in _record(vb, ik0, truth, 16, 0, seed=3)]
    off = {**truth["board"], "camera": truth["board"]["camera"] + np.array([2.0, -1.5, 3.0, 0.5, -0.3, 0.4])}
    assert np.abs(differences(vb, off, ik0, stills)[1]).max() > 1.0  # (the start is off)
    cam, rms = refit(vb, off, ik0, stills)
    assert np.allclose(cam, truth["board"]["camera"], atol=0.02), cam - truth["board"]["camera"]
    assert rms[-1] < 0.05 * rms[0], rms


def test_the_judge_gives_the_plate_pose_its_crank_error_is_taken_from(rig_json):
    """host/cal/geomjudge.py GeomModel.judge: the crank error is crank_error's, and the pose is the still's plate pose (the same
    VisionBoard.estimate), near the pose the record was rendered at."""
    from host.cal.geomjudge import GeomModel

    vb, ik0 = _board(rig_json), CrankIK(rig_json)
    rng = np.random.default_rng(2)
    p = {"lens": np.zeros(9), "camera": rng.normal(0, [1, 1, 1, 0.3, 0.3, 0.3]), "map": np.zeros(3 * vb.n), "place": rng.normal(0, [1, 1, 0.5])}
    d = rng.normal(0, np.tile([0.3, 0.3, 0.3, np.radians(0.3), np.radians(0.3), np.radians(1), 0.2, 0.3, 0.3, 0.3, 0.3], 6))
    beta = np.radians([1.0, 2.0, 0.5, 1.5, 0.8, 2.2])
    doc = json.loads(json.dumps(GS.sections(vb, p, d, {"accepted": True}, beta)))
    m = GeomModel(doc, rig_json)
    for r in _record(vb, ik0, {"board": p, "legs": d, "lash": beta}, 3, 0, seed=4):
        q = np.asarray(r["q"]) + np.radians([0.3, -0.2, 0.1, 0, 0.4, -0.1])
        ids, px = np.asarray(r["ids"]), np.asarray(r["px"])
        e, rms, pose = m.judge(q, ids, px)
        e0, rms0 = m.crank_error(q, ids, px)
        assert np.array_equal(e, e0) and rms == rms0
        assert pose.shape == (6,) and np.abs(pose[:3] - r["pose"][:3]).max() < 0.5, (pose, r["pose"])
        assert np.abs(pose[3:] - r["pose"][3:]).max() < 0.2, (pose, r["pose"])


def test_a_scan_crosses_its_legs_backlash_on_a_line_in_view(rig_json):
    """host/analysis/geomrec.py scan_line: the leg's load runs from one side's SCAN_LOAD to the other's, every pose in BOX, reached and seen."""
    from kin.lash import load

    vb, ik0 = _board(rig_json), CrankIK(rig_json)
    for leg in (0, 3):
        line = GR.scan_line(vb, vb.zeros(), ik0, leg, tries=200)
        L = np.array([load(ik0, p)[leg] for p in line])
        assert len(line) == GR.SCAN_STEPS and min(L[0], L[-1]) <= -GR.SCAN_LOAD and max(L[0], L[-1]) >= GR.SCAN_LOAD, L
        assert ((line >= BOX_LO) & (line <= BOX_HI)).all() and all(ik0.reach(p)[1].all() for p in line)
        assert np.allclose(np.diff(line, axis=0), (line[1] - line[0]))  # (a straight line, evenly spaced)


@pytest.mark.slow
def test_a_record_in_another_encoder_frame_has_its_offset_fitted(rig_json):
    """A record taken after a rezero (another rev: its drives' count relabelled) reads every crank off by an offset the files do not
    hold; geomfit gives that rev its own six (geomsolve shift) and the rest of the fit is the one-frame fit's."""
    vb, ik0 = _board(rig_json), CrankIK(rig_json)
    rng = np.random.default_rng(11)
    truth = {"board": {**vb.zeros(), "camera": rng.normal(0, [1, 1, 1, 0.3, 0.3, 0.3])}, "legs": np.zeros(66), "lash": np.radians(rng.uniform(0.5, 2.0, 6))}
    truth["legs"][5 :: MK.NL] = np.radians(rng.uniform(-2, 2, 6))
    shift = np.radians(rng.uniform(-3, 3, 6))  # (rev 2 reads each crank this much less than rev 1)
    doc = json.loads(json.dumps({"rev": 1, **GS.sections(vb, vb.zeros(), np.zeros(66), {})}))
    a = [{**r, "rev": 1} for r in _record(vb, ik0, truth, 30, 8, seed=7, reversed_min=6)]
    b = [{**r, "rev": 2, "q": (np.asarray(r["q"]) - shift).tolist()} for r in _record(vb, ik0, truth, 24, 0, seed=9, reversed_min=4)]
    assert GF.frames(doc, a + b) == {1: 0, None: 0, 2: 1}
    res = GF.fit(doc, rig_json, a + b, max_nfev=40, log=lambda s: None)
    got = res["fit"].values[ID.MECH]["shift"]
    assert np.allclose(np.degrees(got), np.degrees(shift), atol=0.05), (np.degrees(got), np.degrees(shift))
    assert res["held"]["tip_mm"][1] < 0.1, res["held"]


def test_a_held_out_view_out_of_reach_is_refused_by_its_record(rig_json):
    """A record whose board views put a held-out pose out of the mechanism's reach is refused by name: the first evaluation used to raise the
    IK's bare 'out of reach', which named no record (#917). The record is another frame's (rev 2), as the crash was."""
    vb, ik0 = _board(rig_json), CrankIK(rig_json)
    rng = np.random.default_rng(11)
    truth = {"board": {**vb.zeros(), "camera": rng.normal(0, [1, 1, 1, 0.3, 0.3, 0.3])}, "legs": np.zeros(66), "lash": np.radians(rng.uniform(0.5, 2.0, 6))}
    truth["legs"][5 :: MK.NL] = np.radians(rng.uniform(-2, 2, 6))
    doc = json.loads(json.dumps({"rev": 1, **GS.sections(vb, vb.zeros(), np.zeros(66), {})}))
    a = [{**r, "rev": 1, "rec": "a"} for r in _record(vb, ik0, truth, 30, 8, seed=7, reversed_min=6)]
    b = [{**r, "rev": 2, "rec": "b", "px": (np.asarray(r["px"]) + 150.0).tolist()} for r in _record(vb, ik0, truth, 24, 8, seed=9, reversed_min=4)]
    with pytest.raises(ValueError, match=r"geomfit: held-out poses out of reach for b \(rev 2, frame 1\)"):
        GF.fit(doc, rig_json, a + b, max_nfev=1, log=lambda s: None)


def test_the_rulers_gap_is_the_plates_underside_over_the_top_plate(rig_json):
    """host/sense/ruler.py: CAD's faces (catalog bboxes) carried to the pose: 1:1 with z, and the doc's 156.1 mm at home (§8)."""
    from core.paths import ASSETS
    from host.sense.ruler import GapObs, PlateGap
    from space.scene import home_pose

    g = PlateGap.of_assets(ASSETS, CrankIK(rig_json).center)
    h = home_pose()
    assert abs(g.predict(h) - 156.06) < 0.01, g.predict(h)
    assert abs(g.predict(h + np.array([0, 0, 1.0, 0, 0, 0])) - g.predict(h) - 1.0) < 1e-9
    assert g.residual(h, {}, GapObs(157.0, 1.0))[0] == pytest.approx(g.predict(h) - 157.0)
    with pytest.raises(ValueError, match="no home stills"):
        GF.ruler_still(rig_json, CrankIK(rig_json).center, {"gap_mm": 157.0, "rev": 5}, [{"tag": "home", "q": [0] * 6, "rev": 1}], {1: 0, None: 0})


@pytest.mark.slow
def test_a_tight_ruler_is_not_outvoted_as_an_outlier(rig_json):
    """The ruler is a reference, fitted quadratically (host/cal/geomsolve.py loss): read 5 mm off what the stills say, at 0.1 mm, it
    pulls the fitted gap to itself; under the robust loss the hundreds of stills' side would have won (12-01: 0.2 mm changed nothing)."""
    from core.paths import ASSETS
    from host.sense.ruler import PlateGap

    vb, ik0 = _board(rig_json), CrankIK(rig_json)
    rng = np.random.default_rng(3)
    truth = {
        "board": {**vb.zeros(), "camera": rng.normal(0, [0.5, 0.5, 0.5, 0.2, 0.2, 0.2])},
        "legs": np.zeros(66),
        "lash": np.radians(rng.uniform(0.5, 2.0, 6)),
    }
    doc = json.loads(json.dumps({"rev": 1, **GS.sections(vb, vb.zeros(), np.zeros(66), {})}))
    rows = [{**r, "rev": 1} for r in _record(vb, ik0, truth, 36, 6, seed=5, reversed_min=6)]
    rows[0] = {**rows[0], "tag": "home"}
    gap_true = PlateGap.of_assets(ASSETS, ik0.center).predict(np.asarray(rows[0]["pose"], float))
    want = gap_true + 5.0
    res = GF.fit(doc, rig_json, rows, max_nfev=60, log=lambda s: None, refs=[{"gap_mm": want, "sd_mm": 0.1, "rev": 1}])
    got = res["gaps"][0]["fit"]
    assert got - gap_true > 3.5, (got, want, gap_true)  # (most of the 5 mm: the stills still push back; the robust loss left it at the truth)
