"""#1781: a G474 reset leaves the lamp at 0 and the camera blind; the power-up companion
(host/served/realpowerup.py look, through host/session/powerverb.py restore_lamp) re-sends the level
`light set` last asked (host/safety/lampwant.py, the motor supply's last-asked record), on the emulator
exactly as on the board. No record: 1.0. Asked 0: stays 0. Unreadable record: nothing is restored --
the supply's rule (supplywant.py), because the record may have been a deliberate 0."""

from __future__ import annotations

from hwc.motor import wire
from host.machine import light
from host.safety.lampwant import LampWant
from host.safety.supplywant import SupplyWant
from host.served import realcmd
from host.served.realpowerup import Powerup
from host.session import powerverb
from tests.emufix import cold_fixture
from tests.livestub import double_live, session_stub
from tests.machinestub import MachineStub
from hwc.motor.linkvocab import LIGHT_QUERY


class LampBoard(MachineStub):
    """The board as the lamp sees it: a level on the wire, 0 after a reset, every send recorded."""

    def __init__(self) -> None:
        super().__init__()
        self.level = 0
        self.sent: list[int] = []

    def light(self, level: int) -> wire.LightState:
        if level != LIGHT_QUERY:
            self.level = level
            self.sent.append(level)
        return wire.LightState(level=self.level, seq=0)

    def motor_supply(self) -> str:
        return "on"  # (the supply restore in the same look: nothing owed, nothing sent)

    def reset(self) -> None:
        self.level = 0  # (PE3's PWM after a G474 reset)
        self.sent.clear()


def _session(tmp_path, machine=None):
    return session_stub(
        machine=machine or LampBoard(),
        lamp=LampWant(tmp_path / "lamp.json"),
        supply=SupplyWant(tmp_path / "motor_supply.json"),
        waiting=None,
        await_turns=lambda: None,
        power_step=lambda: False,
    )


def _live(session):
    out = []
    return double_live(out.append, session=session), out


def _set(session, level: float):
    live, out = _live(session)
    realcmd.light(live, "page", {"action": "set", "level": level, "id": 1})
    return out[-1]


def _look(session):
    live, _ = _live(session)
    return Powerup(live).look()


def test_a_reset_lamp_is_resent_at_the_asked_level_by_the_companions_look(tmp_path):
    s = _session(tmp_path)
    assert _set(s, 0.5)["data"] == {"level": 0.5}
    assert s.machine.sent == [500]
    s.machine.reset()
    assert _look(s) is False  # (the look itself reports the wait, as before)
    assert s.machine.sent == [500] and light.get(s.machine) == {"level": 0.5}
    _look(s)
    assert s.machine.sent == [500]  # (the board reads what was asked: nothing is resent)


def test_a_restored_lamp_is_told_to_every_page(tmp_path):
    """A page that read the lamp between the reset and the restore showed it off while it was lit."""
    s = _session(tmp_path)
    _set(s, 0.5)
    s.machine.reset()
    live, out = _live(s)
    Powerup(live).look()
    assert out == [{"type": "light", "action": "get", "ok": True, "data": {"level": 0.5}}]
    Powerup(live).look()
    assert len(out) == 1  # (nothing restored, nothing said)


def test_asked_zero_stays_zero_across_a_reset(tmp_path):
    s = _session(tmp_path)
    _set(s, 0.0)
    s.machine.reset()
    _look(s)
    assert s.machine.sent == [] and light.get(s.machine) == {"level": 0.0}


def test_no_record_sends_the_level_the_camera_needs(tmp_path):
    s = _session(tmp_path)  # (no `light set` ever: no record)
    _look(s)
    assert s.machine.sent == [1000]


def test_an_unreadable_record_restores_nothing(tmp_path):
    """The supply's rule: a record that cannot be read may have been a deliberate 0, so the hub does not
    turn the lamp on by itself (supplywant.py: a deliberate off hides the same way)."""
    path = tmp_path / "lamp.json"
    path.write_text("half a file")
    s = _session(tmp_path)
    assert s.lamp.want is None
    _look(s)
    assert s.machine.sent == []


def test_a_lamp_record_the_session_never_got_sends_nothing(tmp_path):
    s = _session(tmp_path)
    s.lamp = None  # (open did not finish: as restore_supply with no supply record)
    assert powerverb.restore_lamp(s) is None
    assert s.machine.sent == []


def test_the_record_survives_a_new_hub(tmp_path):
    s = _session(tmp_path)
    _set(s, 0.25)
    fresh = _session(tmp_path, machine=s.machine)  # (a restarted hub: a new session, the same record)
    s.machine.reset()
    _look(fresh)
    assert s.machine.sent == [250]


emu = cold_fixture("emu")


def test_the_emulator_restores_the_lamp_the_same_way(emu):
    s = emu
    assert s.lamp is not None
    live, _ = _live(s)
    realcmd.light(live, "page", {"action": "set", "level": 0.6, "id": 1})
    assert light.get(s.machine) == {"level": 0.6}
    light.set_level(s.machine, 0.0)  # (the board after an emulated reset; bypasses the record, as a reset does)
    powerverb.restore_lamp(s)
    assert light.get(s.machine) == {"level": 0.6}
    realcmd.light(live, "page", {"action": "set", "level": 0.0, "id": 2})
    light.set_level(s.machine, 0.5)
    powerverb.restore_lamp(s)
    assert light.get(s.machine) == {"level": 0.0}  # (asked 0 stays 0 on the emulator too)
