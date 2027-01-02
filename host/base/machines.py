"""This repo's machines: where each one's headers are, and the Stewart's facts for what is the Stewart's alone (host/base/fwcfg.py reads only the
header it is given)."""

from __future__ import annotations

import math
from pathlib import Path

from host.base import fwcfg

MACHINES = Path(__file__).resolve().parents[2] / "firmware" / "g474" / "machines"


def header(name: str) -> Path:
    """The machine.h of the machine `name`."""
    return MACHINES / name / "machine.h"


HEADER = header("stewart")
BOARD = HEADER.with_name("board.h")
STEWART = fwcfg.machine(HEADER)


def const(name: str) -> float:
    """`FW_<name>`'s value in the Stewart's machine.h or the core's fw_cfg.h."""
    return fwcfg.machine_const(name, HEADER)


N = STEWART.n
QOK_ALL = (1 << N) - 1  # STATUS.qok when every leg's q is valid (fw_config.c: (1u << FW_N) - 1)
MAX_TURNS = STEWART.max_turns  # |whole turns| a CONFIG or ORIGIN may name
RATIO = int(STEWART.ratio[0])  # (one gearbox on every leg)
QREF_MAX = (MAX_TURNS + 1) * 2 * math.pi / RATIO  # CONFIG q_ref: what fw_config_ref accepts
# crank deg: how far a drive must be sent and read for the follow check (host/link/reads.py `follow_stalls`: its last two arguments)
FOLLOW_TRAVEL_DEG = (const("FOLLOW_MOVE"), const("FOLLOW_SPAN"))
