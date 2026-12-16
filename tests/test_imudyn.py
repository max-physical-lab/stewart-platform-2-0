"""The plate IMU's identification (host/cal/imudyn.py, imureport.py) recovers a known truth (host/emu/imusim.py): the ESP's clock offset,
drift and wrap; the IMU's lag, mount, sensitivities, biases, place; the base's level; its noise floor. And the CAD's mount
(host/sense/imumount.py) and the campaign's line reading (host/analysis/imuana.py load_imu)."""

from __future__ import annotations

import json

import numpy as np
import pytest
from scipy.spatial.transform import Rotation

from host.analysis import imuana
from host.cal import imudyn as D
from host.cal import imureport as RP
from host.emu import imusim as S
from host.sense import imumount as IM


@pytest.fixture(scope="module")
def mount():
    return IM.plate_frame()


@pytest.fixture(scope="module")
def campaign(mount):
    A = IM.candidates(mount)[0] @ Rotation.from_rotvec(np.radians([1.5, -2.0, 1.0])).as_matrix()
    tr = S.Truth(A=A, r=mount.r + np.array([3.0, -2.0, 4.0]))
    rec = S.record(tr, secs=50)
    t = D.host_times(rec["stamp"], rec["arrive"])
    m = D.motion(rec["enc_t"], rec["enc_pose"])
    sp = D.holds(m)
    g = D.fit_gyro(m, t, rec["w"], IM.candidates(mount)[0])
    R, fm = D.hold_means(m, t, rec["f"], g.tau, sp)
    doc = RP.summary([m], t, rec["w"], rec["f"], R, fm, mount.r, IM.candidates(mount)[0], sp)
    return tr, rec, t, doc


def test_the_cad_puts_the_imu_at_the_rim_beside_legs_4_and_5_its_board_radial(mount):
    """cad/imu.step: the module 144 mm out (the plate is Ø280: it hangs over the rim), 8.5 mm below the plate's top (43 mm above the
    plate frame's origin), at the azimuth of legs 4 and 5's plate joints (−30°); its board's normal radial."""
    r = mount.r
    assert np.hypot(r[0], r[1]) == pytest.approx(144.0, abs=0.1)
    assert np.degrees(np.arctan2(r[1], r[0])) == pytest.approx(-30.0, abs=0.1)
    assert r[2] == pytest.approx(43.0 - 8.5, abs=0.1)
    assert mount.radial @ r[:3] / np.hypot(r[0], r[1]) == pytest.approx(1.0, abs=1e-6)
    fr = IM.candidates(mount)
    assert len(fr) == 8 and all(np.allclose(A.T @ A, np.eye(3)) and np.linalg.det(A) == pytest.approx(1.0) for A in fr)
    assert np.allclose(fr[0][:, 0], [0, 0, 1]) and np.allclose(
        fr[0][:, 2], mount.radial
    )  # x up, z radial: the 12-04 still's


def test_a_line_reads_in_g_rad_s_and_its_range():
    got = IM.parse("imu 17016 -648 2816 131 0 -131 0 0012345")
    assert got is not None
    f, w, temp, s = got
    assert f == pytest.approx([17016 / 16384, -648 / 16384, 2816 / 16384])
    assert (
        w == pytest.approx(np.radians([1.0, 0.0, -1.0]), rel=1e-3)
        and temp == pytest.approx(21.0)
        and s == pytest.approx(0.12345)
    )
    got = IM.parse("imu 8192 0 0 131 0 0 0 0000000", IM.Range(1, 1, 2))
    assert got is not None
    f4, w5, _, _ = got
    assert f4[0] == pytest.approx(1.0) and np.degrees(w5[0]) == pytest.approx(2.0, rel=1e-3)
    assert IM.parse("imu none (no ack at 0x68)") is None and IM.parse("imu 1 2 3 4 5 6 7 123") is None
    assert IM.parse_cfg("ok imu accel=4g gyro=500dps dlpf=2") == IM.Range(1, 1, 2)
    assert IM.parse_cfg("ok imu rate=1000") is None


def test_the_esp_clock_maps_through_its_wrap_and_drift_by_the_least_delay():
    rng = np.random.default_rng(0)
    host = np.arange(0, 300, 0.01)
    esp = host * (1 + 40e-6) + 77.0
    arrive = host + 0.003 + rng.exponential(0.004, host.size)
    t = D.host_times(np.mod(esp, 100.0), arrive)
    assert np.abs(t - (host + 0.003)).max() < 2e-4  # (the least delay is left in: τ takes it)
    keep = (host < 100) | (
        host > 245
    )  # a gap of 145 s (the bench's link losses): a wrap and more inside it, no step back to see
    t = D.host_times(np.mod(esp, 100.0)[keep], arrive[keep])
    assert np.abs(t - (host + 0.003)[keep]).max() < 2e-4


def test_the_gyro_gives_the_lag_the_mount_its_sensitivity_and_bias(campaign):
    tr, _, _, doc = campaign
    g = doc["gyro"]["per_motion"][0]
    assert g["tau_ms"] == pytest.approx((tr.lag + 0.002) * 1e3, abs=0.3)
    assert D.angle(np.array(doc["gyro"]["A"]), tr.A) < np.radians(0.05)
    assert np.array(g["k"]) == pytest.approx(tr.kg, abs=3e-3)
    assert np.array(g["bias_dps"]) == pytest.approx(np.degrees(tr.bg), abs=0.02)


def test_a_one_axis_motion_leaves_the_other_turns_at_the_prior_and_says_so(mount):
    """The bench's 12-05 records rolled only (rates 25 : 1.4 : 0.9 °/s): a free fit took k to 0.19 and 2.09 and the mount 34-42° off. With
    the priors, k stays in the datasheet's band, the mount near the CAD's, and the turns the roll leaves free report their prior's sd."""
    A0 = IM.candidates(mount)[0]
    tr = S.Truth(A=A0 @ Rotation.from_rotvec(np.radians([1.5, -2.0, 1.0])).as_matrix(), r=mount.r)
    rec = S.record(tr, secs=40, moves=(0, 0, 0, 1, 0, 0))  # (roll only, holds and waves: a c1205 chirp record)
    t = D.host_times(rec["stamp"], rec["arrive"])
    m = D.motion(rec["enc_t"], rec["enc_pose"])
    g = D.fit_gyro(m, t, rec["w"], A0)
    assert np.abs(g.k - 1).max() < 2 * D.KG_TOL and D.angle(g.A, A0) < 2 * D.ROT_TOL
    pinned = np.asarray(g.sd["rot"]) < 0.5 * D.ROT_TOL
    assert (
        pinned.sum() == 2
    )  # (a roll pins the two turns that would tilt the roll axis in the sensor's frame; the turn about it stays free)
    assert (
        g.gains_held and (g.k == 1).all()
    )  # (a roll cannot separate the gains from the encoders' own error: held at the datasheet, #364; tests/test_imudyn_gains.py)


def test_single_axis_motions_fitted_as_one_pin_the_whole_mount(mount):
    """12-05 imu-1205g: one chirp per axis, each pinning the mount about two axes only; the report took the best one's mount (5.2° from
    the CAD's, spread 9.4°) into the static fit (tilt vs the encoders 0.97° rms). A roll and a pitch fitted as one pin all three turns."""
    A0 = IM.candidates(mount)[0]
    tr = S.Truth(A=A0 @ Rotation.from_rotvec(np.radians([1.5, -2.0, 1.0])).as_matrix(), r=mount.r)
    ms, ts, ws, at = [], [], [], 0.0
    for moves in (
        (0, 0, 0, 1, 0, 0),
        (0, 0, 0, 0, 1, 0),
    ):  # (the two records laid end to end on one clock, as one tap's)
        rec = S.record(tr, secs=40, moves=moves)
        t = D.host_times(rec["stamp"], rec["arrive"])
        shift = at - min(t.min(), rec["enc_t"].min())
        ms.append(D.motion(rec["enc_t"] + shift, rec["enc_pose"]))
        ts.append(t + shift)
        ws.append(rec["w"])
        at = max(ts[-1].max(), ms[-1].t.max()) + 5.0
    t, w = np.concatenate(ts), np.concatenate(ws)
    one = [D.fit_gyro(m, t, w, A0) for m in ms]
    g = D.fit_gyro(ms, t, w, A0)
    assert all((np.asarray(h.sd["rot"]) < 0.5 * D.ROT_TOL).sum() == 2 for h in one)
    assert (np.asarray(g.sd["rot"]) < 0.5 * D.ROT_TOL).all()
    assert np.degrees(D.angle(g.A, tr.A)) < 0.2
    for u in np.eye(3)[
        :2
    ]:  # (the gyro's reading of each turned axis; the yaw's sensor axis is not turned here: its k stays at the prior)
        assert g.k * (g.A.T @ u) == pytest.approx(tr.kg * (tr.A.T @ u), abs=3e-3)


def test_the_holds_give_level_sensitivity_and_bias_the_motion_the_lever_arm(campaign):
    tr, _, _, doc = campaign
    s = doc["static"]
    assert np.array(s["level_deg"]) == pytest.approx(np.degrees(tr.level), abs=0.05)
    assert np.array(s["k"]) == pytest.approx(tr.ka, abs=0.01)
    assert np.array(s["bias_g"]) == pytest.approx(tr.ba, abs=0.005)
    assert max(s["tilt_vs_encoders_deg"]) < 0.05
    assert np.array(doc["lever"]["r_mm"]) == pytest.approx(tr.r, abs=1.5)


def test_the_noise_floor_and_the_response_are_the_sensors(campaign):
    tr, _, _, doc = campaign
    fl = doc["floor"]
    assert np.array(fl["gyro_dps_rthz"]) == pytest.approx(np.degrees(tr.noise_g) / np.sqrt(500), rel=0.15)
    assert np.array(fl["accel_ug_rthz"]) == pytest.approx(tr.noise_a / np.sqrt(500) * 1e6, rel=0.15)
    band = doc["response"][0]["axes"][0][1]  # x, 1-3 Hz: the motion's own band
    assert band["coherence"] > 0.999 and band["gain"] == pytest.approx(1.0, abs=0.01) and abs(band["phase_deg"]) < 0.5


def test_the_stills_pick_the_sensor_frame(mount):
    fr = IM.candidates(mount)
    rng = np.random.default_rng(3)
    R = Rotation.from_euler("ZYX", rng.uniform(-1, 1, (12, 3)) * [15, 12, 12], degrees=True).as_matrix()
    up = np.einsum("nji,j->ni", R, D.EZ)
    for k in (0, 1, 5):
        i, err = IM.pick(fr, up, up @ fr[k] + rng.normal(0, 0.003, (12, 3)))
        assert i == k and err[k] < np.radians(0.5) < np.sort(err)[1]


def test_the_taps_lines_load_with_their_arrival_on_the_link_clock(tmp_path):
    (tmp_path / "clock.jsonl").write_text(
        "\n".join(
            json.dumps(r)
            for r in ({"mono": 10.0, "t": 1010.004}, {"mono": 11.0, "t": 1011.006}, {"mono": 12.0, "t": None})
        )
    )
    lines = [  # (the hub's 16-bit seq wraps; a reply's older lines come again)
        {"seq": 65535, "mono": 10.4, "text": "imu 0 8192 0 0 0 0 0 0040000"},
        {"seq": 0, "mono": 10.5, "text": "imu 8192 0 0 0 0 0 0 0050000"},
        {"seq": 65535, "mono": 10.4, "text": "imu 0 8192 0 0 0 0 0 0040000"},
        {"seq": 1, "mono": 10.6, "text": "pong 123"},
        {
            "seq": 2,
            "mono": 10.7,
            "text": "ok imu accel=8g gyro=250dps dlpf=3",
        },  # (the lines after it are read at these ranges, #1047)
        {"seq": 3, "mono": 10.8, "text": "imu 8192 0 0 0 0 0 0 0060000"},
    ]
    (tmp_path / "imu.jsonl").write_text("\n".join(map(json.dumps, lines)))
    d = imuana.load_imu(tmp_path, IM.Range(1, 0, 0))
    assert d["off"] == pytest.approx(1000.006) and d["arrive"] == pytest.approx([1010.406, 1010.506, 1010.806])
    assert d["stamp"] == pytest.approx([0.4, 0.5, 0.6]) and d["f"][1:] == pytest.approx(
        np.array([[1.0, 0, 0], [2.0, 0, 0]])
    )


def test_the_campaigns_holds_tilt_and_turn_the_plate_both_ways_and_its_motions_fit_a_tape():
    from host.analysis import imurec
    from space.scene import home_pose

    rows = imurec.plan(24, seed=1)
    assert [r["k"] for r in rows if r["home"]] == [0, 6, 12, 18]
    off = np.array([r["target"] for r in rows if not r["home"]]) - home_pose()
    assert (np.abs(off) <= imurec.HOLD_SPAN).all()
    assert all(
        ((off[:, j] > imurec.HOLD_SPAN[j] / 3).any() and (off[:, j] < -imurec.HOLD_SPAN[j] / 3).any())
        for j in (3, 4, 5)
    )
    assert all(p["secs"] <= 90 for _, p in imurec.MOTIONS)  # (a recording's 2 min)
