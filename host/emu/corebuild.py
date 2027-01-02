"""The Stewart's build of the shared firmware core (hwc/motor/emu/lib.py): the headers of firmware/g474/machines/<name>/,
firmware/common and the drives' supply."""

from __future__ import annotations

from core import paths
from host.base import machines
from hw.supply import MACHINE_VDC
from hwc.motor.emu import lib


def build_of(name: str = "stewart") -> lib.Build:
    return lib.Build(name, machines.header(name), (paths.FW_G474.parent / "common",), MACHINE_VDC)


BUILD = build_of()
