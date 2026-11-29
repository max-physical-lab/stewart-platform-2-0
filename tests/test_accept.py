"""The motion acceptance (host/accept.py, 16 M7): the 26 motions as data, the sequence's geometry, the legsd baseline pins, the metrics on
frames, and the run loop against a fake hub (no server: stamp-free)."""

import json
import math

import numpy as np
import pytest

from host import accept


def test_there_are_26_motions_24_roundtrips_and_the_sequence_at_two_speeds():
    ms = accept.motions()
    assert len(ms) == 26 and len({m["id"] for m in ms}) == 26
    assert sum(m["kind"] == "roundtrip" for m in ms) == 24 and sum(m["kind"] == "sequence" for m in ms) == 2
    assert {m["vmax"] for m in ms} == {60, 250}
    for m in ms:
        if m["kind"] == "roundtrip":
            t, home = m["waypoints"]
            assert home == [0.0] * 6 and sum(1 for v in t if v != 0) == 1  # one axis, out and back to home


def test_the_roundtrip_targets_are_the_85_percent_edges():
    got = {m["id"] for m in accept.motions() if m["kind"] == "roundtrip" and m["vmax"] == 60}
    assert got == {f"rt-{n}-60" for n in ("x+62", "x-62", "y+68", "y-54", "z+120", "z-19", "roll+33", "roll-33", "pitch+38", "pitch-38",
                                           "yaw+57", "yaw-57")}


def test_the_sequence_is_14_waypoints_four_tilts_each_with_15_mm_along_the_normal():
    pts = accept.sequence()
    assert len(pts) == 14 and pts[0] == [0.0] * 6 and pts[-1] == [0.0] * 6
    for k, (roll, pitch) in enumerate(accept.TILTS):
        tilt, along, back = pts[1 + 3 * k: 4 + 3 * k]
        assert tilt == [0.0, 0.0, 0.0, roll, pitch, 0.0] and back == tilt
        assert along[3:] == [roll, pitch, 0.0]
        assert math.isclose(float(np.linalg.norm(along[:3])), accept.NORMAL_MM, rel_tol=1e-6)
        assert np.allclose(along[:3], accept.normal(roll, pitch) * accept.NORMAL_MM, atol=1e-5)


def test_the_normal_is_the_third_column_of_pose_rotation():
    from balance.kin import pose_rotation  # the host's own convention (R = Rz·Ry·Rx)

    for roll, pitch in accept.TILTS:
        assert np.allclose(accept.normal(roll, pitch), pose_rotation(roll, pitch, 0.0)[:, 2], atol=1e-9)


def test_the_data_file_is_the_motions_and_the_baseline_is_the_felix_runs():
    doc = accept.load()
    assert doc["motions"] == accept.motions()
    assert doc["baseline"]["roundtrip"]["max_err_deg"] == 2.707 and doc["baseline"]["sequence"]["max_err_deg"] == 1.637
    assert doc["baseline"]["sequence"]["worst_run"] == "run-20261129-120000" and doc["baseline"]["roundtrip"]["n_runs"] == 52


def test_the_data_file_on_disk_matches_motions(tmp_path):
    out = tmp_path / "m.json"
    accept.write_data(out)
    assert json.loads(out.read_text()) == json.loads(accept.DATA.read_text())


def frame(q_deg, qt_deg=None, qd_deg=None, mode="idle"):
    r = np.radians
    return {"mode": mode, "host": {"q": r(q_deg).tolist(), "qTarget": r(qt_deg if qt_deg is not None else q_deg).tolist(),
                                   "qd": None if qd_deg is None else r(qd_deg).tolist()}}


def test_the_crank_error_is_encoder_against_command_in_degrees():
    assert accept.crank_error_deg(frame([1, 2, 3, 4, 5, 6], [1, 2.5, 3, 4, 5, 6])) == pytest.approx(0.5)
    assert accept.crank_error_deg({"host": {"q": None, "qTarget": [0] * 6}}) is None


def test_the_peak_speed_is_the_largest_crank_rate_in_degrees_per_second():
    assert accept.peak_dps(frame([0] * 6, qd_deg=[10, -250, 3, 0, 0, 0])) == pytest.approx(250)
    assert accept.peak_dps(frame([0] * 6)) is None


def test_the_verdict_is_against_both_the_error_and_the_delay_of_the_baseline():
    base = accept.BASELINE["roundtrip"]
    assert accept.verdict(2.0, 12.0, base) == "pass"
    assert accept.verdict(2.8, 12.0, base) == "fail"
    assert accept.verdict(2.0, 20.0, base) == "fail"
    assert accept.verdict(0.0, None, base) == "fail: never moved"


def test_a_hub_takes_vmax_only_when_its_move_verb_says_so():
    assert accept.supports_vmax({"verbs": [{"type": "move", "args": "target:pose speed?:num vmax?:num"}]})
    assert not accept.supports_vmax({"verbs": [{"type": "move", "args": "target:pose speed?:num dry?:bool"}]})


class FakeHub:
    """A client with a crank that follows each move's target at its own pace: one frame per call, `moving` frames of mode move, then rest."""

    def __init__(self, step_deg, moving=3, lag_deg=0.2):
        self.planned, self.step, self.moving, self.lag = [], step_deg, moving, lag_deg
        self.q = np.zeros(6)
        self.n = 0
        self.frames_left = 0
        self.sent = []

    def command(self, msg, until=None, timeout=5.0):
        self.sent.append(msg)
        self.planned.append(msg)
        self.frames_left = self.moving
        self.target = self.q + np.radians(self.step)

    def frame(self, fresh=False, timeout=5.0):
        if self.frames_left > 0:
            self.frames_left -= 1
            self.q = self.q + (self.target - self.q) * 0.5
            return {"mode": "move", "host": {"q": self.q.tolist(), "qTarget": self.target.tolist(), "qd": [0.5] * 6}}
        return {"mode": "idle", "host": {"q": self.q.tolist(), "qTarget": self.q.tolist(), "qd": [0.0] * 6}}


def test_a_motion_runs_each_waypoint_and_reports_error_delay_and_peak():
    hub = FakeHub(step_deg=[1.0] * 6)
    m = {"id": "t", "kind": "roundtrip", "vmax": 60, "waypoints": [[1, 0, 0, 0, 0, 0], [0] * 6]}
    r = accept.run_motion(hub, m, {"vmax": 60}, None)
    assert [x["vmax"] for x in hub.sent] == [60, 60]
    assert "refused" not in r and r["max_err_deg"] > 0 and r["delay_ms"] is not None and r["peak_dps"] == pytest.approx(math.degrees(0.5), abs=0.1)


def test_a_motion_the_hub_refuses_is_recorded_as_refused():
    from host.client import Refused

    class Refusing(FakeHub):
        def command(self, msg, until=None, timeout=5.0):
            raise Refused("move", "leaves the space")

    r = accept.run_motion(Refusing(step_deg=[0.0] * 6), {"id": "t", "waypoints": [[0] * 6]}, {"vmax": 60}, None)
    assert r == {"id": "t", "refused": "leaves the space"}


def test_the_ratio_fallback_sends_speed_not_vmax():
    hub = FakeHub(step_deg=[1.0] * 6)
    accept.run_motion(hub, {"id": "t", "waypoints": [[0] * 6]}, {"vmax": 60}, 0.5)
    assert hub.sent[0]["speed"] == 0.5 and "vmax" not in hub.sent[0]
