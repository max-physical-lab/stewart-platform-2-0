"""Leg numbering: one convention for everything a human reads.

A leg is numbered 1..6, counter-clockwise from +X (twin/catalog.py), and that number is the leg's drive ID: part names
`legs/leg_1/…`, stop texts "L1 R1 limit", pages, logs, the CAN address of an identity legmap (host/calib.py). Arrays
(rig["legs"], q, calibration lists) stay 0-based and are indexed by `index` = number − 1. This module is the only
place the two meet: build a name with `root(index)`, read one back with `index_of(name)`, print `number(index)`.
"""

from __future__ import annotations

import re

PREFIX = "legs/leg_"
LEG = re.compile(r"^legs/leg_(\d+)(?:/|$)")


def number(index: int) -> int:
    """The leg's number (what a human reads) from its array index."""
    return int(index) + 1


def root(index: int) -> str:
    """`legs/leg_<number>`: the part-name prefix of the leg at this array index."""
    return f"{PREFIX}{number(index)}"


def index_of(name: str) -> int | None:
    """The array index of the leg a part name belongs to, or None (frame/, platform/, …)."""
    m = LEG.match(name)
    return None if m is None else int(m.group(1)) - 1
