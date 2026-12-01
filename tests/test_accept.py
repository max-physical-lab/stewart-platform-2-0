"""The motion acceptance (host/accept.py, 16 M7): the 26 motions as data, the pinned sequence and its provenance, the baseline pins
(both delay columns), the pin's like-for-like delay on ticks, the metrics on frames, and the run loop against a fake hub (stamp-free)."""

import importlib.util
import json
import math
from pathlib import Path

import numpy as np
import pytest

from host import accept

ROOT = Path(__file__).resolve().parents[1]


def _pin():
    spec = importlib.util.spec_from_file_location("accept_pin", ROOT / "tools" / "accept_pin.py")
    assert spec is not None and spec.loader is not None
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def test_there_are_52_motions_12_roundtrips_and_the_sequence_at_four_speeds():
    doc = accept.load()
    ms = doc["motions"]
    assert len(ms) == 52 and len({m["id"] for m in ms}) == 52
    assert sum(m["kind"] == "roundtrip" for m in ms) == 48 and sum(m["kind"] == "sequence" for m in ms) == 4
    assert {m["vmax"] for m in ms} == set(accept.SPEEDS) == {60, 150, 200, 250}
    for m in ms:
        if m["kind"] == "roundtrip":
            t, home = m["waypoints"]
            assert home == [0.0] * 6 and sum(1 for v in t if v != 0) == 1  # one axis, out and back to home


def test_the_roundtrip_targets_are_the_85_percent_edges():
    got = {m["id"] for m in accept.load()["motions"] if m["kind"] == "roundtrip" and m["vmax"] == 60}
    assert got == {f"rt-{n}-60" for n in ("x+62", "x-62", "y+68", "y-54", "z+120", "z-19", "roll+33", "roll-33", "pitch+38", "pitch-38",
                                           "yaw+57", "yaw-57")}


def test_the_sequence_is_the_14_pinned_arrive_poses_in_time_order():
    seq = accept.load()["sequence"]
    assert len(seq["poses"]) == 14 and len(seq["theta_deg"]) == 14 and len(seq["provenance"]) == 14
    assert seq["provenance"] == sorted(seq["provenance"])
    assert seq["provenance"][0] == "run-20261129-115949" and seq["provenance"][-1] == "run-20261129-120006"
    assert all(len(p) == 6 and all(math.isfinite(v) for v in p) for p in seq["poses"])
    assert seq["poses"][-1] == [0.0] * 6  # the last arrive is the bench's home (θ 16 on every leg: pose 0)


def test_each_motion_carries_its_baseline_and_the_sequence_is_the_pinned_one():
    doc = accept.load()
    assert doc["motions"] == accept.motions(doc["sequence"]["poses"], doc["baseline"])
    for m in doc["motions"]:
        assert m["baseline"] == {k: v for k, v in doc["baseline"][m["kind"]].items() if k not in ("provenance", "note")}


def test_the_baseline_pins_both_delay_columns_and_the_worst_runs():
    b = accept.load()["baseline"]
    assert b["roundtrip"]["max_err_deg"] == 3.601 and b["roundtrip"]["worst_run"] == "run-20261129-112837"  # 1.5 x q99 (was the worst run 2.497)
    assert b["roundtrip"]["n_runs"] == 52 and b["roundtrip"]["delay_runs"] == 52
    assert b["sequence"]["max_err_deg"] == 0.972 and b["sequence"]["worst_run"] == "run-20261129-115953"  # was 0.651
    assert b["sequence"]["n_runs"] == 14 and b["sequence"]["delay_runs"] == 14
    assert b["roundtrip"]["per_leg_rule"]["old"] == {"max_err_deg": 2.707, "delay_ms": 13.0, "worst_run": "run-20261129-112717"}
    assert b["roundtrip"]["pin_max_rule"]["previous"]["max_err_deg"] == 2.497 and b["sequence"]["pin_max_rule"]["previous"]["max_err_deg"] == 0.651
    assert b["sequence"]["per_leg_rule"]["old"] == {"max_err_deg": 1.637, "delay_ms": 12.73, "worst_run": "run-20261129-120000"}
    for kind in ("roundtrip", "sequence"):
        assert b[kind]["delay_ms"] > 0 and 10 < b[kind]["run_delay_ms"] < 20  # like-for-like (gated) and legsd's own (kept)


def test_the_pin_is_1_5_q99_and_leave_one_out_fires_nowhere():
    """accept.pin_max (1.5 x q99 of the group's per-run max error) reproduces each stored pin from the stored per-run list; each run
    against the pin of the others fires 0 times (the lists are the provenance runs, the rule is the one in pin_max_rule.rule)."""
    import numpy as np

    for base in accept.load()["baseline"].values():
        x = base["pin_max_rule"]
        m = np.array(x["per_run"]["max_err_deg"])
        assert len(m) == x["n"] == base["n_runs"] and len(x["per_run"]["runs"]) == len(m)
        assert base["max_err_deg"] == round(accept.pin_max(m), 3)
        assert sum(1 for i in range(len(m)) if m[i] > accept.pin_max(np.delete(m, i))) == 0 == x["loo_fires"]


def test_the_pin_tool_refuses_a_stored_baseline_it_does_not_reproduce():
    """The pin tool replaces the stored pins only with --force: a computed baseline that differs in any pinned field is reported."""
    pin = _pin()
    stored = accept.load()["baseline"]
    assert pin.differences(stored, stored) == []
    moved = json.loads(json.dumps(stored))
    moved["roundtrip"]["max_err_deg"] = 2.707
    diffs = pin.differences(stored, moved)
    assert diffs == ["baseline.roundtrip.max_err_deg: stored 3.601, computed 2.707"]


def test_the_data_file_on_disk_is_rebuilt_from_its_own_pins(tmp_path):
    out = tmp_path / "m.json"
    out.write_text(accept.DATA.read_text())
    accept.write_data(out)
    assert json.loads(out.read_text()) == json.loads(accept.DATA.read_text())


def test_the_step_time_is_first_command_to_first_half_degree_step():
    pin = _pin()
    t = [0.0, 0.01, 0.02, 0.03, 0.04, 0.05]
    cmd = [[16.0] * 6, [16.0] * 6, [16.5] * 6, [17.0] * 6, [17.0] * 6, [17.0] * 6]  # command moves at the third tick (t=0.02)
    read = [[16.0] * 6, [16.0] * 6, [16.0] * 6, [16.0] * 6, [16.6] * 6, [17.0] * 6]  # readback steps 0.5° at t=0.04
    ticks = [{"t": a, "theta_cmd": c, "theta_read": r} for a, c, r in zip(t, cmd, read, strict=True)]
    assert pin.step_ms(ticks) == pytest.approx(20.0)  # from the command's start (t=0.02) to the readback's step (t=0.04)


def test_a_run_that_never_steps_has_no_step():
    pin = _pin()
    ticks = [{"t": i * 0.01, "theta_cmd": [16.0] * 6, "theta_read": [16.0] * 6} for i in range(4)]
    assert pin.step_ms(ticks) is None


def test_the_lag_is_the_tapestat_delay_on_the_legs_that_move_fast_enough():
    pytest.importorskip("host.tapes.tapestat", reason="the train's host/tapes/tapestat.py (the lag's one computation)")
    t = np.arange(0.0, 1.0, 0.005)
    cmd = np.stack([np.interp(t, [0, 1], [0, 60 * (i + 1) / 6]) for i in range(6)], 1)  # the legs' peaks: 10, 20, … 60 deg/s
    read = np.stack([np.interp(t - 0.02, t, cmd[:, i]) for i in range(6)], 1)  # the readback follows 20 ms behind
    lag, legs = accept.lag_ms(t, cmd, read)
    # leg 0's peak is 10 deg/s, under one encoder count per fine step (13.7): no delay to find in it, whatever its travel
    assert lag == pytest.approx(20.0, abs=0.5) and legs == [1, 2, 3, 4, 5]


def test_a_still_leg_is_left_out_of_the_lag():
    pytest.importorskip("host.tapes.tapestat", reason="the train's host/tapes/tapestat.py (the lag's one computation)")
    t = np.arange(0.0, 1.0, 0.005)
    cmd = np.zeros((len(t), 6))
    cmd[:, :3] = np.stack([np.interp(t, [0, 1], [0, 60.0]) for _ in range(3)], 1)  # legs 0..2 travel; 3..5 stay
    read = np.stack([np.interp(t - 0.02, t, cmd[:, i]) for i in range(6)], 1)
    lag, legs = accept.lag_ms(t, cmd, read)
    assert legs == [0, 1, 2] and lag == pytest.approx(20.0, abs=0.5)


def test_a_move_with_no_travel_has_no_lag():
    t = np.arange(0.0, 1.0, 0.005)
    assert accept.lag_ms(t, np.zeros((len(t), 6)), np.zeros((len(t), 6))) == (None, [])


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


def test_the_verdict_is_against_the_error_and_the_lag_tolerance():
    base = accept.load()["baseline"]["roundtrip"]
    tol = accept.tolerance_ms(base["delay_ms"], 1.25)  # the real machine's 800 Hz STATUS
    assert accept.verdict(2.0, tol - 0.1, base, tol) == "pass"
    assert accept.verdict(3.7, tol - 0.1, base, tol) == "fail"  # the max error gate: 1.5 x q99 = 3.601
    assert accept.verdict(2.0, tol + 0.1, base, tol) == "fail"
    assert accept.verdict(0.0, None, base, tol) == "fail: no identifiable lag"


def test_the_tolerance_is_the_baseline_plus_two_sample_periods():
    assert accept.tolerance_ms(13.0, 1.25) == pytest.approx(15.5)  # real: 800 Hz STATUS, two periods (2.5 ms)
    assert accept.tolerance_ms(13.0, 10.0) == pytest.approx(33.0)


def test_the_period_is_the_status_rate_on_the_real_machine_and_measured_elsewhere():
    t = np.arange(0.0, 1.0, 0.01)
    assert accept.period_ms("real:/dev/cu.usbmodem101", t) == (pytest.approx(1.25), "STATUS 800 Hz")
    per, src = accept.period_ms("emu", t)
    assert per == pytest.approx(10.0) and src == "measured frame interval"


def test_the_hub_must_name_its_machine():
    assert accept.hub_machine({"machine": "emu"}) == "emu"
    assert accept.hub_machine({"machine": "real:/dev/cu.usbmodem101"}) == "real:/dev/cu.usbmodem101"
    with pytest.raises(RuntimeError, match="names no machine"):
        accept.hub_machine({"verbs": []})


def test_a_hub_takes_vmax_only_when_its_move_verb_says_so():
    assert accept.supports_vmax({"verbs": [{"type": "move", "args": "target:pose speed?:num vmax?:num"}]})
    assert not accept.supports_vmax({"verbs": [{"type": "move", "args": "target:pose speed?:num dry?:bool"}]})


class FakeHub:
    """A client whose crank follows each move's target: one frame per call, `moving` frames of mode move, then rest. A dry move plans
    nothing: it answers its planned peak crank speed, `peak_dps` on every leg."""

    def __init__(self, step_deg, moving=3, peak_dps=120.0):
        self.planned, self.step, self.moving, self.peak = [], step_deg, moving, peak_dps
        self.q = np.zeros(6)
        self.frames_left = 0
        self.sent = []

    def move(self, target, speed=1.0, dry=False, timeout=5.0):
        assert dry and speed == 1.0, "emulation dry-runs each waypoint at speed 1"
        self.sent.append({"type": "move", "target": list(target), "speed": speed, "dry": True})
        return {"type": "planned", "dry": True, "peak_dps": [self.peak] * 6}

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
    assert "refused" not in r and r["max_err_deg"] > 0 and r["step_ms"] is not None and len(r["samples"]["t"]) > 0
    assert r["peak_dps"] == pytest.approx(math.degrees(0.5), abs=0.1)


def test_a_motion_the_hub_refuses_is_recorded_as_refused():
    from host.client import Refused

    class Refusing(FakeHub):
        def command(self, msg, until=None, timeout=5.0):
            raise Refused("leaves the space")

    r = accept.run_motion(Refusing(step_deg=[0.0] * 6), {"id": "t", "waypoints": [[0] * 6]}, {"vmax": 60}, None)
    assert r == {"id": "t", "refused": "leaves the space"}


def test_the_emulated_ratio_is_vmax_over_the_dry_run_peak_and_at_most_one():
    hub = FakeHub(step_deg=[1.0] * 6, peak_dps=120.0)
    assert accept.emulated_ratio(hub, [0] * 6, 60.0) == pytest.approx(0.5)
    assert accept.emulated_ratio(hub, [0] * 6, 250.0) == 1.0  # the hub's peak is under vmax: as fast as it goes


def test_an_emulated_motion_runs_each_waypoint_at_its_ratio_and_says_so():
    hub = FakeHub(step_deg=[1.0] * 6, peak_dps=120.0)
    r = accept.run_motion(hub, {"id": "t", "waypoints": [[1, 0, 0, 0, 0, 0], [0] * 6]}, {"vmax": 60}, 60.0)
    assert "vmax" not in hub.sent[-1] and [x["speed"] for x in hub.sent if x.get("dry") is not True] == [0.5, 0.5]
    assert r["ratios"] == [0.5, 0.5] and r["label"] == "vmax 60 emulated by ratio 0.5000"
    assert "refused" not in r


def test_the_baseline_records_its_origin():
    """The pins are the legsd real-machine measurement (the acceptance gate is defined against it): the file says which commit set them and when."""
    o = accept.load()["origin"]
    assert o["commit"] == "b09f9879" and o["date"] == "2026-11-29" and o["machine"].startswith("real")
