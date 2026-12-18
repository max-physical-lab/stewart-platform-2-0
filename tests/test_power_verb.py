"""host/session/powerverb.py: the power verb's one handler, backend by machine and rig (host/session/backends.py). Stubs only: each backend is a recorder, so this
is the dispatch, the holds, and the refusals before any machine action."""

import threading
from types import SimpleNamespace

import pytest

from host.link import wire
from host.safety import supplywant
from host.safety.supplywant import SupplyWant
from host.served import realcmd
from host.session import powerverb
from host.session.basicmodes import Hold
from tests.livestub import live_stub, session_stub, stops_for
from tests.livestub import LeaseStub


def platform_live(calls):
    write = lambda action, leg=None: calls.append(("session", action, leg))
    session = session_stub(
        drive_power=write,
        power_rules=lambda action, leg=None: None,
        send_power=write,
        machine=SimpleNamespace(zeros_unverified=None, zeros_injected=None),
    )
    live = live_stub(rig_kind="platform", crank=None, session=session, hold=lambda: calls.append(("hold",)))
    live.stops = stops_for(live)
    return live


def crank_live(calls):
    crank = SimpleNamespace(lock=threading.Lock(), note=None)
    live = live_stub(rig_kind="crank-level", crank=crank, session=None, hold=lambda: calls.append(("hold",)))
    live.stops = stops_for(live)
    return live


def test_a_platform_action_goes_to_the_session_and_the_run_holds_after_it_unless_enable():
    calls = []
    live = platform_live(calls)
    powerverb.power(live, {"type": "power", "action": "release"})
    powerverb.power(live, {"type": "power", "action": "enable"})
    assert calls == [("session", "release", None), ("hold",), ("session", "enable", None)]


def test_an_unknown_action_is_refused_before_the_machine():
    calls = []
    with pytest.raises(ValueError, match="power: 'jump'"):
        powerverb.power(platform_live(calls), {"type": "power", "action": "jump"})
    assert calls == []


def test_a_crank_action_goes_to_the_rig_under_its_lock_with_its_leg(monkeypatch):
    seen = []
    monkeypatch.setattr(
        powerverb.rigverbs, "crank_power", lambda eng, action, leg, epoch=None: seen.append((action, leg))
    )
    calls = []
    powerverb.power(crank_live(calls), {"type": "power", "action": "reboot", "leg": 3})
    powerverb.power(crank_live(calls), {"type": "power", "action": "release"})
    assert seen == [("reboot", 3), ("release", None)] and calls == []  # the crank holds nothing: its engine does


def test_recover_is_the_crank_rigs_ladder_and_refused_elsewhere(monkeypatch):
    with pytest.raises(ValueError, match="not a crank-level rig"):
        powerverb.power(platform_live([]), {"type": "power", "action": "recover"})
    live = crank_live([])
    monkeypatch.setattr(powerverb.rigverbs, "run", lambda eng, action, msg, epoch=None: f"{action} begun")
    powerverb.power(live, {"type": "power", "action": "recover"})
    assert live.crank.note == "recover begun"


def motor_live(*, drives, supply, **fields):
    sent = []

    def motor_power(level):
        sent.append(level)
        return wire.MpwrState(on=level == powerverb.motorsupply.LEVEL["on"], ms=40, dwell_ms=900)

    machine = SimpleNamespace(motor_power=motor_power, motor_supply=lambda: supply)
    session = session_stub(
        machine=machine, host=SimpleNamespace(mode=Hold()), status=lambda: SimpleNamespace(drives=drives)
    )
    live = live_stub(
        rig_kind="platform", crank=None, session=session, hold=lambda: None, lease=LeaseStub(holder="t"), **fields
    )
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
            "data": {"on": False, "ms": 40, "dwell_ms": 900},
        }
    ]
