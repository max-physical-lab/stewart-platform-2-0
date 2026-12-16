"""host/cal/imuid.py: how crooked the IMU sits, from the system's own runs, against a hidden truth (host/emu/imusim.py): the lean about the plate's axes with its
sd, the run-to-run check, what the stills cannot tell (the bias along gravity against its gain), and a gate that refuses a record that does not pin the
mount. And the section it stores (host/cal/imucal.py section_of_identity)."""

from __future__ import annotations

from pathlib import Path

import numpy as np
import pytest
from scipy.spatial.transform import Rotation

from host.cal import calhist, imucal, imuid
from host.cal import imudyn as D
from host.emu import imusim as S
from host.sense import imumount as IM

TURN_DEG = [1.5, -2.0, 1.0]  # the hidden board's turn from the CAD's, about the CAD board's own axes


@pytest.fixture(scope="module")
def A_cad():
    return IM.candidates(IM.plate_frame())[0]


def _runs(A_cad, seeds=(2, 3, 4), moves=(1, 1, 1, 1, 1, 1), secs=40, ba=(0.02, -0.03, 0.146)):
    """The hidden truth's runs laid end to end on one clock (as one tap's): (motions, t, w, f, truth)."""
    tr = S.Truth(
        A=A_cad @ Rotation.from_rotvec(np.radians(TURN_DEG)).as_matrix(),
        r=IM.plate_frame().r,
        ba=np.array(ba),
        level=np.radians([1.0, -0.8]),
    )
    ms, ts, ws, fs, at = [], [], [], [], 0.0
    for seed in seeds:
        rec = S.record(tr, secs=secs, seed=seed, moves=moves)
        t = D.host_times(rec["stamp"], rec["arrive"])
        shift = at - min(t.min(), rec["enc_t"].min())
        ms.append(D.motion(rec["enc_t"] + shift, rec["enc_pose"]))
        ts.append(t + shift)
        ws.append(rec["w"])
        fs.append(rec["f"])
        at = max(ts[-1].max(), ms[-1].t.max()) + 5.0
    return ms, np.concatenate(ts), np.concatenate(ws), np.concatenate(fs), tr


@pytest.fixture(scope="module")
def ident(A_cad):
    ms, t, w, f, tr = _runs(A_cad)
    return imuid.identify(ms, t, w, f, A_cad), tr


def test_the_lean_is_the_hidden_turn_about_the_plates_axes_within_its_sd(ident, A_cad):
    doc, _ = ident
    want = np.degrees(
        A_cad @ np.radians(TURN_DEG)
    )  # (a turn about the board's axes, as the same turn about the plate's)
    b = doc["lean"]["board_deg"]
    got = np.array([b["about_plate_x"], b["about_plate_y"], b["about_plate_z"]])
    assert got == pytest.approx(want, abs=0.25)
    assert np.all(np.abs(got - want) < 3 * np.array(doc["lean"]["board_sd_deg"]))  # (the sd says what it can be off by)
    assert doc["lean"]["normal_lean_deg"] == pytest.approx(np.hypot(want[0], want[1]), abs=0.25)
    assert doc["gate"]["pass"], doc["gate"]["why"]


def test_the_level_and_the_bias_are_the_truths_with_the_mount_in_their_sd(ident):
    doc, tr = ident
    s = doc["static"]
    assert np.array(s["level_deg"]) == pytest.approx(np.degrees(tr.level), abs=0.15)
    assert np.array(s["bias_g"])[1:] == pytest.approx(
        tr.ba[1:], abs=0.004
    )  # (the axes across gravity: pinned; along it the bias trades with the gain)
    assert all(sd > 0 for sd in s["sd_with_mount"]["level_deg"])
    assert doc["stills"] >= imuid.MIN_STILLS


def test_the_runs_agree_and_a_left_out_run_is_predicted(ident):
    doc, _ = ident
    assert len(doc["runs"]) == 3 and all(r["left_out_mount_vs_run_deg"] < 1.0 for r in doc["runs"])
    assert all(
        r["gyro_rms_left_out_dps"] < 1.3 * r["gyro_rms_own_dps"] + 0.05 for r in doc["runs"]
    )  # (the others' mount fits this run as its own does)
    assert max(doc["static"]["left_out_rms_mg"]) < imuid.GATE_PREDICT_MG


def test_the_stills_cannot_tell_the_bias_along_gravity_from_its_gain(ident):
    """The singular direction of the stills' design that the gravity axis's gain and bias make: named, with the sd it leaves."""
    d = ident[0]["static"]["design"]
    assert "k_x" in d["weakest"]["combination"] and "b_x" in d["weakest"]["combination"]
    assert d["sv"][-1] < 0.2 * d["sv"][-2]  # (far weaker than the next direction)


def test_a_record_that_turns_the_plate_about_one_axis_does_not_pass(A_cad):
    ms, t, w, f, _ = _runs(A_cad, moves=(0, 0, 0, 1, 0, 0))
    doc = imuid.identify(ms, t, w, f, A_cad)
    assert not doc["gate"]["pass"] and any("not pinned by the motion" in r for r in doc["gate"]["why"])
    with pytest.raises(ValueError, match="did not pass its gate"):
        imucal.section_of_identity(doc, "x", "now")


def test_one_run_has_no_run_check(A_cad):
    ms, t, w, f, _ = _runs(A_cad, seeds=(2,), secs=60)
    doc = imuid.identify(ms, t, w, f, A_cad)
    assert not doc["gate"]["pass"] and any("one run" in r for r in doc["gate"]["why"])


def test_the_stored_section_reads_back_as_the_calibration_and_carries_the_lean(ident, A_cad):
    doc, tr = ident
    sec = imucal.section_of_identity(doc, "t", "now", [1.0, 2.0, 3.0])
    cal = imucal.of({"imu": sec, "rev": 5})
    assert np.degrees(D.angle(cal.A, tr.A)) < 0.3
    assert sec["r_mm"] == [1.0, 2.0, 3.0] and sec["lean"]["runs"] == 3
    assert sec["lean"]["board_deg"] == doc["lean"]["board_deg"] and sec["lean"]["base_level_deg"] == pytest.approx(
        doc["static"]["level_deg"]
    )


def test_the_words_say_the_lean_and_what_is_not_pinned(ident):
    text = "\n".join(imuid.lines(ident[0]))
    assert "IMU board against the CAD's frame" in text and "not pinned by the stills" in text and "gate: pass" in text


def test_a_passed_identification_is_stored_by_its_one_writer_and_status_reads_the_lean_back(
    ident, A_cad, tmp_path, monkeypatch
):
    import json

    from core import paths
    from host.calrun import caladopt
    from host.cal.calstore import CalStore

    monkeypatch.setenv("SP2_STATE_DIR", str(tmp_path))
    doc, tr = ident
    store = CalStore(tmp_path / "calibration.json", fullsync=False)
    store.update(
        "bringup:test", "seed", lambda d: d.update({"version": 1, "imu": {"r_mm": [1.0, 2.0, 3.0]}}), create=True
    )
    paths.imu_dir("synthetic").mkdir(parents=True, exist_ok=True)
    (paths.imu_dir("synthetic") / "identity.json").write_text(json.dumps(doc))
    said = caladopt.adopt(store, "imu", "synthetic", None, "test")  # (the hub's adopt is the one writer)
    sec = store.read()["imu"]
    assert (
        "synthetic" in said and sec["source"] == "synthetic" and sec["r_mm"] == [1.0, 2.0, 3.0]
    )  # (the lever arm it does not measure is kept)
    got = imuid.summary(sec, A_cad)
    want = np.degrees(A_cad @ np.radians(TURN_DEG))
    assert (
        got["board_deg"] == pytest.approx(want, abs=0.25)
        and got["board_sd_deg"] == sec["lean"]["board_sd_deg"]
        and got["runs"] == 3
    )


def test_stills_that_yaw_the_plate_give_the_bases_level_and_not_the_bias():
    """`level_from_stills` (imurec `level`): level holds at ±18° yaw and ±6° tilts, the mount and sensitivity given; the bias turns with the
    plate and the base's level does not."""
    A, k = np.eye(3), np.array([1.01, 0.99, 1.02])
    level, bias = np.radians([0.4, -1.6]), np.array([0.02, -0.015, 0.14])
    turns = [(0, 0, 0), (0, 0, 18), (0, 0, -18)] * 2 + [(6, 0, 0), (-6, 0, 0), (0, 6, 0), (0, -6, 0), (0, 0, 0)]
    R = np.array([Rotation.from_euler("ZYX", [y, p, r], degrees=True).as_matrix() for r, p, y in turns])
    up = np.einsum("nji,j->ni", R, Rotation.from_rotvec([*level, 0.0]).apply(D.EZ))
    f = k * (up @ A) + bias + np.random.default_rng(1).normal(0.0, 3e-4, (len(R), 3))
    doc = imuid.level_from_stills(R, f, A, k)
    assert doc["why"] == []
    assert np.allclose(doc["level_deg"], np.degrees(level), atol=0.05)
    assert np.allclose(doc["bias_g"], bias, atol=2e-3)
    assert imuid.level_from_stills(R[:3], f[:3], A, k)["why"]  # too few


def test_the_level_is_applied_only_while_nothing_it_was_measured_through_has_changed():
    doc = {imucal.KEY: {"level_rad": np.radians([0.4, -1.6]).tolist()}}

    def entry(rev, actor, keys, source=""):  # (the history's own row type: a field the product reads must exist on it)
        return calhist.Entry(rev, "", actor, "", keys, "", Path("."), None, source)

    history = [entry(1, "ident:imu", ("imu",), "imu")]
    assert np.allclose(imucal.trim_deg(doc, history), [0.4, -1.6])
    assert np.allclose(imucal.trim_deg(doc, [*history, entry(2, "vision:zero", ("zero",), "vision")]), 0.0)
    assert np.allclose(
        imucal.trim_deg(doc, [*history, entry(2, "slip:zero", ("zero",), "slip")]), [0.4, -1.6]
    )  # the IMU's own write agrees with it
    assert np.allclose(imucal.trim_deg({}, history), 0.0)


def test_a_stale_section_says_why_in_one_set_of_words_for_every_caller():
    """#812, #817: the refusal of a fit and the reason a trim is none are one text (the revs that changed what the IMU was measured through)."""

    def entry(rev, actor, keys, source=""):
        return calhist.Entry(rev, "", actor, "", keys, "", Path("."), None, source)

    doc = {"imu": {"level_rad": [0.007, -0.028]}}
    history = [entry(1, "ident:imu", ("imu",))]
    assert imucal.stale_why(history) is None and imucal.trim_why(doc, history) is None
    imucal.refuse_stale(history, "x")  # (fresh: nothing)
    old = [*history, entry(2, "vision:zero", ("zero", "turns"), "vision")]
    said = "the IMU calibration (rev 1) is older than the zeros (rev 2 changed zero, turns): measure it again (imurec level) first"
    assert imucal.stale_why(old) == said and imucal.trim_why(doc, old) == said
    assert imucal.trim_why({}, old) is None  # (no section stored: nothing was left out)
    with pytest.raises(ValueError) as e:
        imucal.refuse_stale(old, "calrun.zero.apply imu")
    assert str(e.value) == "calrun.zero.apply imu: " + said
