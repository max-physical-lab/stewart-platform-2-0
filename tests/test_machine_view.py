"""Machine implementations provide the protocols the hub reads."""

from typing import get_protocol_members

import pytest

from host.emu.cmachine import CMachine
from host.machine.absent import AbsentMachine
from host.machine.machine import MachineView
from host.link.calmodel import IDENTITY
from tests.rtstub import rt_machine as real_machine


def _machines() -> list[MachineView]:
    return [real_machine(IDENTITY), AbsentMachine("unplugged"), CMachine(None, booted=False)]


def test_each_machine_provides_every_member_of_the_view():
    members = get_protocol_members(MachineView)
    assert members
    for m in _machines():
        missing = sorted(n for n in members if not hasattr(m, n))
        assert missing == [], f"{type(m).__name__} lacks {missing}"


@pytest.mark.parametrize("name", ["msg", "reader_failed", "motion_hold", "resume_motion", "link", "take_abandon"])
def test_each_served_machine_provides_what_the_hub_reads_besides(name: str):
    for m in (real_machine(IDENTITY), AbsentMachine("unplugged")):
        assert hasattr(m, name), type(m).__name__
