"""space/limits.py partner_signature on a hand-made rig: it needs no built product, so it runs everywhere (#839: every other test of
it reads web/assets, and a removed rig key went unseen until a full build failed)."""

from __future__ import annotations

import pytest

from space import limits


def _rig(key):
    place = {"R": [[1, 0, 0], [0, 1, 0], [0, 0, 1]], "t": [0.0, 0.0, 5.0]}
    return {"platform": {"ids": ["p"], "center": [0.0, 0.0, 0.0], key: place}, "legs": []}


def test_the_partner_signature_reads_the_zero_placement(monkeypatch):
    monkeypatch.setattr(limits, "leg_signature", lambda rig: "legs")
    monkeypatch.setattr(limits, "slacked", lambda assets: [])
    a = limits.partner_signature(_rig("zero_placement"), {"parts": []})
    moved = _rig("zero_placement")
    moved["platform"]["zero_placement"]["t"] = [0.0, 0.0, 6.0]
    assert limits.partner_signature(moved, {"parts": []}) != a  # the placement is part of what is signed
    with pytest.raises(RuntimeError, match="zero_placement"):
        limits.partner_signature(
            _rig("home"), {"parts": []}
        )  # a rig built before the rename: refused, with the rebuild command
