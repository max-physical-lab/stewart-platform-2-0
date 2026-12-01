"""The machine the host drives (host/machine/machine.py MachineView): the real, absent and simulated machines all provide every member.

The static half is `_machines`' return type: basedpyright (npm run lint) fails when a class lacks a member of the view.
"""

from typing import get_protocol_members

from host.emu.cmachine import CMachine
from host.machine.absent import AbsentMachine
from host.machine.machine import MachineView, ServedMachine
from tests.fake_g474 import FakeG474
from tests.linkkit import machine as real_machine


def _machines() -> list[MachineView]:
    return [real_machine(FakeG474(state="off")), AbsentMachine("unplugged"), CMachine(None, booted=False)]


def test_each_machine_provides_every_member_of_the_view():
    members = get_protocol_members(MachineView)
    assert members
    for m in _machines():
        missing = sorted(n for n in members if not hasattr(m, n))
        assert missing == [], f"{type(m).__name__} lacks {missing}"


def _served() -> list[ServedMachine]:
    return [real_machine(FakeG474(state="off")), AbsentMachine("unplugged")]


def test_each_served_machine_provides_what_the_hub_reads():
    """RealMachine and AbsentMachine carry what the hub's tick and the crank-level rig read besides the view (ServedMachine)."""
    members = get_protocol_members(ServedMachine)
    assert {"msg", "holds", "reader_failed"} <= members
    for m in _served():
        missing = sorted(n for n in members if not hasattr(m, n))
        assert missing == [], f"{type(m).__name__} lacks {missing}"
