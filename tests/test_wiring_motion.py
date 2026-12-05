"""The motion tier (ident/wiring_motion.py): its comparison on synthetic analysis values, its gate on synthetic no-motion lines, and run()
against a fake hub (every way out of the energized part releases; the exit code says what happened). No emulator, no camera."""

from types import SimpleNamespace

import numpy as np
import pytest

from host.base.refused import Refused
from host.cal import legmap_pose
from host.cal.calfile import Outcome
from ident import wiring_motion as WM

LEGMAP = [1, 2, 3, 4, 5, 6]


def _values(legs, signs=(1,) * 6, margin=legmap_pose.MARGIN_MIN + 5):
    return {"leg_of_address": list(legs), "sign_of_address": list(signs), "margin": margin}


def _failed(lines):
    return {x["name"] for x in lines if not x["ok"]}


def test_the_identity_wiring_passes_every_line():
    lines = WM.compare(_values(range(6)), LEGMAP)
    assert all(x["ok"] for x in lines) and len(lines) == 7, [x["name"] for x in lines]


def test_a_swap_of_two_legs_fails_exactly_those_two_lines_and_names_both_ids():
    lines = WM.compare(_values([1, 0, 2, 3, 4, 5]), LEGMAP)
    assert _failed(lines) == {"leg 0 (ID 1)", "leg 1 (ID 2)"}
    assert "IDs 1 and 2 are swapped" in next(x["wire"] for x in lines if x["name"] == "leg 0 (ID 1)")


def test_a_sign_flip_fails_one_line_and_names_its_id():
    lines = WM.compare(_values(range(6), signs=(1, 1, -1, 1, 1, 1)), LEGMAP)
    assert _failed(lines) == {"leg 2 (ID 3)"}
    assert "ID 3 turns leg 2 the wrong way" in next(x["wire"] for x in lines if x["name"] == "leg 2 (ID 3)")


def test_a_small_margin_is_a_failed_probe_line():
    lines = WM.compare(_values(range(6), margin=0.5), LEGMAP)
    assert _failed(lines) == {"probe margin"}


def test_the_board_in_view_check_is_its_own_line():
    checks = [SimpleNamespace(name="board in view at both poses", value=1, limit="== 2", ok=False, warn=False, note="no board")]
    lines = WM.compare(_values(range(6)), LEGMAP, checks)
    assert "board in view at both poses" in _failed(lines)


def test_no_analysed_legmap_is_one_failing_line():
    lines = WM.compare({}, LEGMAP)
    assert _failed(lines) == {"probe analysed"}


def _no_motion(*failing):
    names = ["link up", "firmware hash", "CONFIG crc", "fault", "encoders still", "FDCAN1 (PD0 rx, PD1 tx, IDs 4–6) drives"]
    names += [f"ID {i + 1} (leg {i})" for i in range(6)] + [f"ID {i + 1} (leg {i}) at landing" for i in range(6)]
    return [{"name": n, "ok": n not in failing, "warn": False, "value": "", "expect": "", "wire": ""} for n in names]


def test_a_swaps_failing_landing_lines_carry_over_and_the_move_proceeds():
    """A swap of two IDs: their drives answer (drive lines pass), their landing lines fail, and so does encoders still. The motion tier
    resolves those: it proceeds, and carries them as warnings."""
    blocking, carried = WM.gate(_no_motion("ID 4 (leg 3) at landing", "ID 5 (leg 4) at landing", "encoders still"))
    assert blocking == []
    assert {x["name"].split(": ", 1)[1] for x in carried} == {"ID 4 (leg 3) at landing", "ID 5 (leg 4) at landing", "encoders still"}
    assert all(x["ok"] and x["warn"] for x in carried)


def test_a_silent_drive_refuses_even_though_its_landing_line_fails():
    blocking, _ = WM.gate(_no_motion("ID 5 (leg 4)", "ID 5 (leg 4) at landing"))
    assert {x["name"] for x in blocking} == {"ID 5 (leg 4)", "ID 5 (leg 4) at landing"}


def test_link_fault_crc_and_bus_lines_refuse():
    for bad in ("link up", "firmware hash", "CONFIG crc", "fault", "FDCAN1 (PD0 rx, PD1 tx, IDs 4–6) drives"):
        blocking, _ = WM.gate(_no_motion(bad))
        assert [x["name"] for x in blocking] == [bad], bad


# ---- run() against a fake hub: every way out of the energized part releases, and the exit code says what happened ----


OK_LINES = [{"name": n, "ok": True, "warn": False, "value": "", "expect": "", "wire": ""} for n in ("link up", "ID 1 (leg 0)", "ID 1 (leg 0) at landing")]


class FakeHub:
    def __init__(self, wiring=None, enable_raises=None, release_refusals=0, ended="done"):
        self.calls, self.state = [], "off"
        self.wiring = {"lines": OK_LINES} if wiring is None else wiring
        self.enable_raises, self.release_refusals, self.ended = enable_raises, release_refusals, ended

    def __call__(self, url, timeout=30.0, who=None):  # (stands for hc.Client)
        return self

    def ask(self, msg, timeout=10.0):
        self.calls.append(msg["action"])
        return self.wiring if msg["action"] == "wiring" else {"legmap": [1, 2, 3, 4, 5, 6], "rev": 7}

    def claim(self, timeout=5.0):
        self.calls.append("claim")

    def frame(self):
        return {"host": {"power": {"state": self.state}}, "power_can": {}}

    def wait_for(self, pred, timeout=20.0):
        return pred(self.frame())

    def power(self, action, timeout=5.0, **f):
        self.calls.append(action)
        if action == "enable":
            self.state = "on"  # (the hub may have enabled before the reply was lost)
            if self.enable_raises is not None:
                raise self.enable_raises
        elif action == "release":
            if self.release_refusals > 0:
                self.release_refusals -= 1
                raise Refused("release refused: a crank still moves", re="power")
            self.state = "off"

    def record(self, name, script, timeout=0, **p):
        self.calls.append("record")

    def wait_recorded(self, name, timeout=60.0):
        return {"name": name, "ended": self.ended}

    def close(self):
        self.calls.append("close")


def _run(monkeypatch, tmp_path, hub, resid=1.0):
    from ident import step_homing

    def analyse(ctx, npz):
        o = Outcome()
        o.values = {"leg_of_address": list(range(6)), "sign_of_address": [1] * 6, "margin": legmap_pose.MARGIN_MIN + 5}
        o.check("each command matches its leg's camera change (sigma)", resid, "<= 6", resid <= 6)
        return o

    monkeypatch.setattr(WM.hc, "Client", hub)
    monkeypatch.setattr(WM, "_ik", lambda: None)
    monkeypatch.setattr(WM.legmap_pose, "probe_pose", lambda ik, home, s: np.asarray(home, float) + 1.0)
    monkeypatch.setattr(WM.calmarks, "collect_holds", lambda tape, dest: str(dest))
    monkeypatch.setattr(step_homing, "analyse_legmap_probe", analyse)
    return WM.run("http://fake", tmp_path)


def test_a_clean_probe_passes_and_ends_released(monkeypatch, tmp_path):
    hub = FakeHub()
    lines, code = _run(monkeypatch, tmp_path, hub)
    assert code == WM.PASS and hub.state == "off" and hub.calls.count("release") == 1
    assert any(x["name"] == "released" and x["ok"] for x in lines)


def test_a_probe_the_camera_does_not_explain_fails(monkeypatch, tmp_path):
    lines, code = _run(monkeypatch, tmp_path, FakeHub(), resid=9.0)
    assert code == WM.FAIL and _failed(lines) == {"each command matches its leg's camera change (sigma)"}


@pytest.mark.parametrize("err", [TimeoutError("enable did not take effect"), Refused("enable refused", re="power"), KeyboardInterrupt()])
def test_an_enable_that_raises_is_still_released(monkeypatch, tmp_path, err):
    hub = FakeHub(enable_raises=err)
    if isinstance(err, KeyboardInterrupt):
        with pytest.raises(KeyboardInterrupt):
            _run(monkeypatch, tmp_path, hub)
    else:
        lines, code = _run(monkeypatch, tmp_path, hub)
        assert code == WM.FAIL and "probe ran to its end" in _failed(lines)
    assert "release" in hub.calls and hub.state == "off"


def test_a_refused_release_is_asked_again_and_a_last_refusal_fails_the_run_without_raising(monkeypatch, tmp_path):
    hub = FakeHub(release_refusals=1)
    _, code = _run(monkeypatch, tmp_path, hub)
    assert code == WM.PASS and hub.calls.count("release") == 2 and hub.state == "off"
    hub = FakeHub(release_refusals=WM.RELEASE_TRIES)
    lines, code = _run(monkeypatch, tmp_path, hub)
    assert code == WM.FAIL and _failed(lines) == {"released"} and hub.calls.count("release") == WM.RELEASE_TRIES


def test_a_probe_cut_short_is_not_analysed(monkeypatch, tmp_path):
    hub = FakeHub(ended="stopped")
    lines, code = _run(monkeypatch, tmp_path, hub)
    assert code == WM.FAIL and _failed(lines) == {"probe ran to its end"} and hub.state == "off"


def test_no_lines_from_the_no_motion_check_refuses_before_any_claim(monkeypatch, tmp_path):
    hub = FakeHub(wiring={"ok": False})
    lines, code = _run(monkeypatch, tmp_path, hub)
    assert code == WM.REFUSED and "claim" not in hub.calls and "enable" not in hub.calls


def test_a_probe_pose_out_of_reach_refuses_before_the_claim(monkeypatch, tmp_path):
    hub = FakeHub()

    def unreachable(ik, home, s):
        raise ValueError("the probe pose is out of reach")

    monkeypatch.setattr(WM.legmap_pose, "probe_pose", unreachable)
    monkeypatch.setattr(WM.hc, "Client", hub)
    monkeypatch.setattr(WM, "_ik", lambda: None)
    with pytest.raises(ValueError):
        WM.run("http://fake", tmp_path)
    assert "claim" not in hub.calls and "enable" not in hub.calls
