"""The motion tier (ident/wiring_motion.py): its comparison on synthetic analysis values, its gate on synthetic no-motion lines, and run()
against a fake hub (every way out of the energized part releases; the exit code says what happened). No emulator, no camera."""

import time
from types import SimpleNamespace

import numpy as np
import pytest

from host.base.linkvocab import MOVING
from host.base.refused import Refused
from host.cal import legmap_pose
from host.cal.calfile import Outcome
from host.client.api import Client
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
    checks = [
        SimpleNamespace(
            name="board in view at both poses", value=1, limit="== 2", ok=False, warn=False, note="no board"
        )
    ]
    lines = WM.compare(_values(range(6)), LEGMAP, checks)
    assert "board in view at both poses" in _failed(lines)


def test_no_analysed_legmap_is_one_failing_line():
    lines = WM.compare({}, LEGMAP)
    assert _failed(lines) == {"probe analysed"}


def _no_motion(*failing):
    names = [
        "link up",
        "firmware hash",
        "CONFIG crc",
        "fault",
        "encoders still",
        "FDCAN1 (PD0 rx, PD1 tx, IDs 4–6) drives",
    ]
    names += [f"ID {i + 1} (leg {i})" for i in range(6)] + [f"ID {i + 1} (leg {i}) vs last rest" for i in range(6)]
    return [{"name": n, "ok": n not in failing, "warn": False, "value": "", "expect": "", "wire": ""} for n in names]


def test_a_swaps_failing_last_rest_lines_carry_over_and_the_move_proceeds():
    """A swap of two IDs: their drives answer (drive lines pass), their last-rest lines fail, and so does encoders still. The motion tier
    resolves those: it proceeds, and carries them as warnings."""
    blocking, carried = WM.gate(_no_motion("ID 4 (leg 3) vs last rest", "ID 5 (leg 4) vs last rest", "encoders still"))
    assert blocking == []
    assert {x["name"].split(": ", 1)[1] for x in carried} == {
        "ID 4 (leg 3) vs last rest",
        "ID 5 (leg 4) vs last rest",
        "encoders still",
    }
    assert all(x["ok"] and x["warn"] for x in carried)


def test_a_silent_drive_refuses_even_though_its_last_rest_line_fails():
    blocking, _ = WM.gate(_no_motion("ID 5 (leg 4)", "ID 5 (leg 4) vs last rest"))
    assert {x["name"] for x in blocking} == {"ID 5 (leg 4)", "ID 5 (leg 4) vs last rest"}


def test_link_fault_crc_and_bus_lines_refuse():
    for bad in ("link up", "firmware hash", "CONFIG crc", "fault", "FDCAN1 (PD0 rx, PD1 tx, IDs 4–6) drives"):
        blocking, _ = WM.gate(_no_motion(bad))
        assert [x["name"] for x in blocking] == [bad], bad


# ---- run() against a fake hub: every way out of the energized part releases, and the exit code says what happened ----


OK_LINES = [
    {"name": n, "ok": True, "warn": False, "value": "", "expect": "", "wire": ""}
    for n in ("link up", "ID 1 (leg 0)", "ID 1 (leg 0) vs last rest")
]


ROUTINE_ID = "0123456789abcdef"  # (the id the fake hub gives a compiled routine; saved as `legmap-<its first 10>`)


class FakeHub(Client):
    """hc.Client as the hub answers it (host/safety/powerrules.py STATES, firmware/g474/core/fw_power.c): Enable only from off/stopped,
    a refused Enable turns nothing on; Stop from on/enabling ends stopped, from off/stopped it is refused, in a trip fault it never takes
    effect (power() times out); Release refused while off or moving (power_can.release "moving" on the frame after); `ended`: how the
    probe ended and the state it left ("stopped": cut by a Stop, "fault": a trip); after a release, `after_off` scripts the states the
    next frames read (the firmware says off at once and may turn back on in fault when a drive refuses F3 0). A subclass of the real Client with
    no socket: what the fake does not override (`save_routine`: the routines verb's compile and save, answered by `ask`) is the real method, so a
    verb the probe calls that the Client does not have fails here, and one the fake lacks is the Client's own (#441)."""

    def __init__(
        self,
        wiring=None,
        enable_raises=None,
        release_raises=(),
        ended="done",
        after_off=(),
        braking=(),
        state="off",
        enable_applied: bool | str = False,
    ):
        self.calls, self.state, self.pending, self.braking, self.moving, self.now = [], state, [], braking, [], False
        self.records: list[tuple[str, str, dict]] = []  # (name, script, params) of each `record`
        self.enable_applied = (
            enable_applied  # (a refused Enable the board took: its reply lost, the hub says "no reply")
        )
        self.wiring = {"lines": OK_LINES} if wiring is None else wiring
        self.enable_raises, self.release_raises, self.ended, self.after_off = (
            enable_raises,
            list(release_raises),
            ended,
            [list(x) for x in after_off],
        )

    def __call__(self, url, timeout=30.0, who=None):  # (stands for hc.Client)
        return self

    def ask(self, msg, timeout=10.0):
        self.calls.append(msg["action"])
        if msg["action"] == "wiring":
            return self.wiring
        if msg["type"] == "routines":  # (compile: the routine's id; save: an empty answer)
            return {"id": ROUTINE_ID} if msg["action"] == "compile" else {}
        return {"legmap": [1, 2, 3, 4, 5, 6], "rev": 7}

    def claim(self, timeout=5.0):
        self.calls.append("claim")

    def frame(self, fresh=False, timeout=5.0):
        if self.state == "released":
            self.pending, self.state = (self.after_off.pop(0) if self.after_off else ["off"]), "off"
        if self.pending:
            self.state = self.pending.pop(0)
        self.now = self.moving.pop(0) if self.moving else False
        return {"host": {"power": {"state": self.state}}, "power_can": {"release": "moving"} if self.now else {}}

    def wait(self, state, timeout=20.0):
        if self.state in ("enabling", "clearing", "booting"):
            self.state = "stopped"  # (a clear ends stopped or off: fw_steps.c cleared)
        return self.state in state

    def wait_for(self, pred, timeout=20.0):
        return pred(self.frame())

    def power(self, action, timeout=5.0, **f):
        self.calls.append(action)
        getattr(self, f"_{action}")()

    def _enable(self):
        if self.state not in ("off", "stopped") or isinstance(self.enable_raises, Refused):
            if self.enable_applied == "late":  # (the frames say so a moment later)
                self.pending = ["off", "on"]
            elif self.enable_applied:
                self.state = "on"
            raise self.enable_raises or Refused("enable: not now", re="power")
        self.state = "on"  # (another error: the hub may have enabled before the reply was lost)
        if self.enable_raises is not None:
            raise self.enable_raises

    def _stop(self):
        if self.state in ("off", "stopped"):
            raise Refused(f"stop: not while {self.state}", re="power")
        if self.state == "fault":
            raise TimeoutError("power stop did not take effect within 10.0 s")
        self.state = "stopped"
        self.moving = list(self.braking)  # (the Stop's braking: each frame after it, moving or not)

    def _release(self):
        if self.state not in ("on", "stopped", "fault"):  # (fw_power.c release_from)
            raise Refused(f"release: not while {self.state}", re="power")
        if self.now or (self.moving and self.moving[0]):
            raise Refused(f"release: {MOVING}", re="power", code="moving")
        if self.release_raises:
            err = self.release_raises.pop(0)
            if isinstance(err, Refused):
                self.moving = [
                    True
                ]  # (the next frame may read moving after any refusal: the host's crank reads are not the firmware's)
            raise err
        self.state = "released"

    def record(self, name, script, timeout=0, **p):
        self.calls.append("record")
        self.records.append((name, script, p))

    def wait_recorded(self, name, timeout=60.0):
        self.state = {"stopped": "stopped", "fault": "fault", "clearing": "clearing"}.get(self.ended, self.state)
        return {"name": name, "ended": self.ended}

    def close(self):
        self.calls.append("close")


def _run(monkeypatch, tmp_path, hub, resid=1.0, analyse_raises=None, sleep=lambda s: None):
    from ident import step_homing

    def analyse(ctx, npz):
        if analyse_raises is not None:
            raise analyse_raises
        o = Outcome()
        o.values = {"leg_of_address": list(range(6)), "sign_of_address": [1] * 6, "margin": legmap_pose.MARGIN_MIN + 5}
        o.check("each command matches its leg's camera change (sigma)", resid, "<= 6", resid <= 6)
        return o

    monkeypatch.setattr(WM.hc, "Client", hub)
    monkeypatch.setattr(WM, "probe_ik", lambda: None)
    # Keep pytest and the fake hub on the real clock. Only wiring's sleeps belong to this test.
    monkeypatch.setattr(WM, "time", SimpleNamespace(sleep=sleep, monotonic=time.monotonic, strftime=time.strftime))
    monkeypatch.setattr(WM.legmap_pose, "probe_pose", lambda ik, home, s: np.asarray(home, float) + 1.0)
    monkeypatch.setattr(WM.calmarks, "collect_holds", lambda tape, dest: str(dest))
    monkeypatch.setattr(step_homing, "analyse_legmap_probe", analyse)
    return WM.run("http://fake", tmp_path)


def _off(hub):
    return hub.frame()["host"]["power"]["state"] == "off"


def test_a_clean_probe_passes_and_ends_released(monkeypatch, tmp_path):
    hub = FakeHub()
    lines, code = _run(monkeypatch, tmp_path, hub)
    assert code == WM.PASS and _off(hub) and hub.calls.count("release") == 1
    assert hub.calls.index("stop") < hub.calls.index(
        "release"
    )  # (stopped first: a settling crank does not refuse the release)
    assert any(x["name"] == "released" and x["ok"] for x in lines)
    assert [(script, p) for _, script, p in hub.records] == [
        ("routine", {"routine": f"legmap-{ROUTINE_ID[:10]}"})
    ]  # (the probe plays the saved routine)


def test_the_release_waits_for_the_cranks_to_rest_after_the_stop(monkeypatch, tmp_path):
    """The emulated hub refused a release right after the Stop as moving (its braking): the release waits for REST_FRAMES at rest in a
    row (a frame at rest between two moving ones is not rest)."""
    hub = FakeHub(braking=(True, False, True, True))
    _, code = _run(monkeypatch, tmp_path, hub)
    assert code == WM.PASS and hub.calls.count("release") == 1 and _off(hub)


def test_a_probe_the_camera_does_not_explain_fails(monkeypatch, tmp_path):
    lines, code = _run(monkeypatch, tmp_path, FakeHub(), resid=9.0)
    assert code == WM.FAIL and _failed(lines) == {"each command matches its leg's camera change (sigma)"}


@pytest.mark.parametrize(
    "err", [TimeoutError("enable did not take effect"), ConnectionError("link closed"), KeyboardInterrupt()]
)
def test_an_enable_that_raises_is_still_released_and_fails_the_run(monkeypatch, tmp_path, err):
    hub = FakeHub(enable_raises=err)
    lines, code = _run(monkeypatch, tmp_path, hub)
    assert code == WM.FAIL and _failed(lines) == {"probe ran to its end"} and "release" in hub.calls and _off(hub)


def test_an_enable_the_hub_refuses_is_a_refusal_and_needs_no_release(monkeypatch, tmp_path):
    hub = FakeHub(enable_raises=Refused("enable: not now", re="power"))
    lines, code = _run(monkeypatch, tmp_path, hub)
    assert (
        code == WM.REFUSED and _failed(lines) == {"enable"} and "release" not in hub.calls and "record" not in hub.calls
    )


def test_a_release_lost_on_the_link_is_asked_again(monkeypatch, tmp_path):
    for err in (TimeoutError("no answer"), KeyboardInterrupt()):  # (a Ctrl-C during the release does not end it)
        hub = FakeHub(release_raises=[err])
        _, code = _run(monkeypatch, tmp_path, hub)
        assert code == WM.PASS and hub.calls.count("release") == 2 and _off(hub), err
    hub = FakeHub(release_raises=[TimeoutError("no answer")] * WM.RELEASE_TRIES)
    lines, code = _run(monkeypatch, tmp_path, hub)
    assert code == WM.FAIL and _failed(lines) == {"released"} and hub.calls.count("release") == WM.RELEASE_TRIES


def test_a_release_the_hub_refuses_is_not_asked_again(monkeypatch, tmp_path):
    """A refusal may ask for a confirmation (a G474 flashed before #678, over legs with no crank angle); asking again would confirm it."""
    hub = FakeHub(
        release_raises=[Refused("release: Stop and support it, then Release again within 10 s to confirm", re="power")]
    )
    lines, code = _run(monkeypatch, tmp_path, hub)
    assert code == WM.FAIL and _failed(lines) == {"released"} and hub.calls.count("release") == 1
    assert "Refused" in next(x["value"] for x in lines if x["name"] == "released")


def test_off_that_turns_to_fault_is_released_again_from_the_fault(monkeypatch, tmp_path):
    hub = FakeHub(after_off=[("off", "fault")])
    _, code = _run(monkeypatch, tmp_path, hub)
    assert code == WM.PASS and hub.calls.count("release") == 2 and _off(hub)
    hub = FakeHub(after_off=[("off", "fault")] * WM.RELEASE_TRIES)
    lines, code = _run(monkeypatch, tmp_path, hub)
    assert code == WM.FAIL and _failed(lines) == {"released"} and hub.calls.count("release") == WM.RELEASE_TRIES
    assert next(x["value"] for x in lines if x["name"] == "released") == "off, then fault"


def test_a_state_on_its_way_is_waited_out_before_the_release(monkeypatch, tmp_path):
    hub = FakeHub(ended="clearing")
    lines, code = _run(monkeypatch, tmp_path, hub)
    assert (
        code == WM.FAIL and _failed(lines) == {"probe ran to its end"} and hub.calls.count("release") == 1 and _off(hub)
    )


def test_an_enable_refused_for_no_reply_that_the_board_took_is_released_and_fails(monkeypatch, tmp_path):
    hub = FakeHub(enable_raises=Refused("power enable: no reply from the G474", re="power"), enable_applied=True)
    lines, code = _run(monkeypatch, tmp_path, hub)
    assert code == WM.FAIL and _failed(lines) == {"enable"} and hub.calls.count("release") == 1 and _off(hub)


def test_an_enable_the_board_took_that_the_frames_show_late_is_not_nothing_moved(monkeypatch, tmp_path):
    """Off on the first frame after the refused Enable, on 0.5 s later: released and FAIL, not exit 2 (OFF_HOLD)."""
    hub = FakeHub(enable_raises=Refused("power enable: no reply from the G474", re="power"), enable_applied="late")
    lines, code = _run(monkeypatch, tmp_path, hub)
    assert code == WM.FAIL and _failed(lines) == {"enable"} and hub.calls.count("release") == 1 and _off(hub)


def test_anything_unforeseen_in_the_release_is_a_failed_try_and_a_line(monkeypatch, tmp_path):
    hub = FakeHub(release_raises=[AttributeError("frame has no host")] * WM.RELEASE_TRIES)
    lines, code = _run(monkeypatch, tmp_path, hub)
    assert code == WM.FAIL and _failed(lines) == {"released"} and hub.calls.count("release") == WM.RELEASE_TRIES


def test_a_refused_enable_on_a_held_plate_is_a_fail_not_nothing_moved(monkeypatch, tmp_path):
    """Enable refused while the machine held (stopped): the release lets the plate go, so the run did move something."""
    hub = FakeHub(enable_raises=Refused("enable: not now", re="power"), state="stopped")
    lines, code = _run(monkeypatch, tmp_path, hub)
    assert code == WM.FAIL and _failed(lines) == {"enable"} and hub.calls.count("release") == 1 and _off(hub)


def test_an_unwritable_log_does_not_skip_the_release(monkeypatch, tmp_path):
    (tmp_path / "energized.log").mkdir()  # (opening it to append fails: IsADirectoryError)
    hub = FakeHub()
    _, code = _run(monkeypatch, tmp_path, hub)
    assert code == WM.PASS and hub.calls.count("release") == 1 and _off(hub)


def test_an_analysis_that_raises_after_the_release_is_a_fail_not_a_refusal(monkeypatch, tmp_path):
    hub = FakeHub()
    lines, code = _run(monkeypatch, tmp_path, hub, analyse_raises=ValueError("no holds in the tape"))
    assert code == WM.FAIL and _failed(lines) == {"probe analysed"} and _off(hub)


@pytest.mark.parametrize("ended", ["stopped", "fault"])
def test_a_probe_cut_short_is_not_analysed_and_released_from_where_it_stopped(monkeypatch, tmp_path, ended):
    """Cut by a Stop (stopped) or a trip (fault): the release is sent at once (a Stop there is refused, or never takes effect)."""
    hub = FakeHub(ended=ended)
    lines, code = _run(monkeypatch, tmp_path, hub)
    assert code == WM.FAIL and _failed(lines) == {"probe ran to its end"} and _off(hub)
    after = hub.calls[hub.calls.index("record") :]
    assert "stop" not in after and after.count("release") == 1


def test_a_release_refused_as_moving_is_tried_again(monkeypatch, tmp_path):
    hub = FakeHub(
        release_raises=[
            Refused("release: the platform is moving (stop, let it come to rest)", re="power", code="moving")
        ]
    )
    _, code = _run(monkeypatch, tmp_path, hub)
    assert code == WM.PASS and hub.calls.count("release") == 2 and _off(hub)


def test_a_ctrl_c_in_the_pause_between_tries_is_one_failed_try(monkeypatch, tmp_path):
    pauses = []

    def sleep(s):
        pauses.append(s)
        if s == 1.0 and len(pauses) == 1:
            raise KeyboardInterrupt

    class HubWithUnrelatedWait(FakeHub):
        def frame(self, fresh=False, timeout=5.0):
            time.sleep(0)
            return super().frame(fresh=fresh, timeout=timeout)

    hub = HubWithUnrelatedWait(release_raises=[TimeoutError("no answer")])
    _, code = _run(monkeypatch, tmp_path, hub, sleep=sleep)
    assert (
        code == WM.PASS and hub.calls.count("release") == 2 and _off(hub) and pauses.count(1.0) == 2
    )  # (a second between tries)


@pytest.mark.parametrize("wiring", [{"ok": False}, {"lines": []}])
def test_no_lines_from_the_no_motion_check_refuses_before_any_claim(monkeypatch, tmp_path, wiring):
    hub = FakeHub(wiring=wiring)
    lines, code = _run(monkeypatch, tmp_path, hub)
    assert code == WM.REFUSED and "claim" not in hub.calls and "enable" not in hub.calls


def test_a_probe_pose_out_of_reach_refuses_before_the_claim(monkeypatch, tmp_path):
    hub = FakeHub()

    def unreachable(ik, home, s):
        raise ValueError("the probe pose is out of reach")

    monkeypatch.setattr(WM.legmap_pose, "probe_pose", unreachable)
    monkeypatch.setattr(WM.hc, "Client", hub)
    monkeypatch.setattr(WM, "probe_ik", lambda: None)
    with pytest.raises(ValueError):
        WM.run("http://fake", tmp_path)
    assert "claim" not in hub.calls and "enable" not in hub.calls
