"""The machine the host drives (host/machine/machine.py MachineView): the real, absent and simulated machines all provide every member.

The static half is `_machines`' return type: basedpyright (npm run lint) fails when a class lacks a member of the view.
"""

from typing import get_protocol_members

from host.emu.cmachine import CMachine
from host.machine.absent import AbsentMachine
from host.machine.machine import MachineView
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
