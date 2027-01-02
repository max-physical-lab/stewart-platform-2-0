"""Platform power command dispatch and state replies."""

from types import SimpleNamespace

import pytest

from kin.crank import ZERO
from hwc.serve.refused import Refused
from hwc.motor import wire
from host.safety import supplywant
from host.safety.supplywant import SupplyWant
from host.served import realcmd
from host.session import powerverb
from hwc.serve.machine.modes import Hold
from tests.livestub import host_stub, live_stub, session_stub, stops_for
from tests.livestub import LeaseStub


def platform_live(calls):
    write = lambda action, leg=None, by=None: calls.append(("session", action, by and by["page"]))
    session = session_stub(
        drive_power=write,
        power_rules=lambda action, leg=None: None,
        send_power=write,
        machine=SimpleNamespace(zeros_unverified=None),
        host=host_stub(),
    )
    live = live_stub(session=session, hold=lambda: calls.append(("hold",)))
    live.stops = stops_for(live)
    return live


def test_a_platform_action_goes_to_the_session_with_who_asked_and_the_run_holds_after_it_unless_enable():
    calls = []
    live = platform_live(calls)
    powerverb.power(live, {"type": "power", "action": "release"}, "p1")
    powerverb.power(live, {"type": "power", "action": "enable"}, "p1")
    assert calls == [("hold",), ("session", "release", "p1"), ("hold",), ("session", "enable", "p1")]


def test_a_release_stops_what_keeps_the_plate_moving_before_it_asks():
    """The rules refuse a release over a moving crank; the mode that moves it (a ball on its way, a script) goes on longer than the release is asked again."""
    calls = []
    live = platform_live(calls)

    def drive_power(action, leg=None, by=None):
        if ("hold",) not in calls:
            raise Refused("release: still moving", code="moving")
        calls.append((action,))

    live.session.drive_power = drive_power
    powerverb.power(live, {"type": "power", "action": "release"})
    assert ("release",) in calls


def test_an_unknown_action_is_refused_before_the_machine():
    calls = []
    with pytest.raises(ValueError, match="power: 'jump'"):
        powerverb.power(platform_live(calls), {"type": "power", "action": "jump"})
    assert calls == []


def motor_live(*, drives, supply, **fields):
    sent = []

    def motor_power(level):
        sent.append(level)
        return wire.MpwrState(on=level == powerverb.motorsupply.LEVEL["on"], ms=40, dwell_ms=900)

    machine = SimpleNamespace(motor_power=motor_power, motor_supply=lambda: supply)
    session = session_stub(
        machine=machine, host=SimpleNamespace(mode=Hold(ZERO)), status=lambda: SimpleNamespace(drives=drives)
    )
    live = live_stub(session=session, hold=lambda: None, lease=LeaseStub(holder="t"), **fields)
    live.stops = stops_for(live)
    return live, sent


def test_motor_on_is_refused_over_a_drive_that_is_on_while_the_supply_is_on():
    live, sent = motor_live(drives=["off"] * 5 + ["on"], supply="on")
    with pytest.raises(ValueError, match="a drive is on"):
        powerverb.power(live, {"type": "power", "action": "motor", "state": "on"})
    assert sent == []


def test_motor_on_is_taken_when_the_supply_is_off_whatever_the_last_read_of_a_drive_said():
    # a drive read 'on' before the supply was cut stays 'on' in the last status (no reads come): refusing on it kept the supply off for ever (bench 12-11)
    live, sent = motor_live(drives=["off"] * 5 + ["on"], supply="off")
    powerverb.power(live, {"type": "power", "action": "motor", "state": "on"})
    assert sent == [powerverb.motorsupply.LEVEL["on"]]


@pytest.mark.parametrize("state", ["off", "on"])
def test_a_motor_command_that_could_not_be_saved_is_done_and_says_so(tmp_path, monkeypatch, state):
    live, sent = motor_live(drives=["off"] * 6, supply="off")
    live.session.supply = want = SupplyWant(tmp_path / "motor_supply.json")
    assert "unsaved" not in powerverb.motor(live, {"state": state})  # (saved: nothing to say)
    want.path.unlink()

    def full(*a, **k):
        raise OSError("disk full")

    monkeypatch.setattr(supplywant, "replace_file", full)
    said = powerverb.motor(live, {"state": state})
    assert sent == [powerverb.motorsupply.LEVEL[state]] * 2 and said["on"] is (
        state == "on"
    )  # (the switch is never held back)
    assert f"motor {state} was not saved" in said["unsaved"] and "switches the motor supply on again" in said["unsaved"]


def test_power_motor_answers_the_asking_page_with_the_state_the_board_said():
    said = []
    live, _ = motor_live(drives=["off"] * 6, supply="off", _out=said.append)
    realcmd.REAL_HANDLERS["power"](live, "p1", {"type": "power", "action": "motor", "state": "ask", "id": "cli-1"})
    assert said == [
        {
            "type": "power",
            "action": "motor",
            "to": "p1",
            "id": "cli-1",
            "ok": True,
            "data": {"on": False},
        }
    ]


def test_a_motor_off_whose_page_left_is_logged_as_that_pages(caplog):
    """It runs with nobody leading (hwc.serve.control check_run): the lease no longer says who cut the supply."""
    live, sent = motor_live(drives=["off"] * 6, supply="on", _out=lambda m: None)
    live.lease = LeaseStub(holder=None)
    realcmd.REAL_HANDLERS["power"](live, 7, {"type": "power", "action": "motor", "state": "off"})
    assert sent == [powerverb.motorsupply.LEVEL["off"]]
    assert [r.getMessage() for r in caplog.records if "motor power off" in r.getMessage()] == ["motor power off: who=7"]
