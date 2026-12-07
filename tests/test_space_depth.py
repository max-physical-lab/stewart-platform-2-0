"""space/depth.py: how deep two parts are into each other (Space.report's signed d)."""

from space.runtime import Space
from space.scene import load_scene


def _contacts(sp, z):
    """The pairs report at a straight z (pose [0, 0, z, 0, 0, 0]) with d ≤ 0, keyed by (a, b)."""
    sp.reset()
    return {(p["a"], p["b"]): p["d"] for p in sp.report([0, 0, z, 0, 0, 0])["pairs"] if p["d"] <= 0}


def test_a_contact_reports_how_deep_it_is():
    """Space.report's d is signed (space/depth.py): pressed down past the first contact on the −z walk, each
    crank_yoke × rod end_plate pair goes deeper with z, from about 0."""
    sp = Space()
    try:
        # bracket the first contact on the −z walk: none at home (z 0), some at z −60; bisect it
        free, pressed = 0.0, -60.0
        assert not _contacts(sp, free) and _contacts(sp, pressed), "no contact bracket on the −z walk"
        for _ in range(16):
            mid = (free + pressed) / 2
            free, pressed = (free, mid) if _contacts(sp, mid) else (mid, pressed)
        z0 = pressed  # the first contact (within 60/2¹⁶ mm)
        # probe inputs, not expectations: offsets past the first contact, 0.9 and 1.5 mm apart (z0 resolves to 60/2¹⁶ mm)
        seen = [_contacts(sp, z) for z in (z0 - 0.2, z0 - 1.1, z0 - 2.6)]
    finally:
        sp.close()
    assert seen[0].keys() == seen[1].keys() == seen[2].keys() and len(seen[0]) == 2 * len(
        load_scene().rig["legs"]
    )  # two crank_yoke × rod end_plate pairs per leg
    for k in seen[0]:
        # derived margins: depth 0.2 mm past contact stays within its 0.2 mm probe offset (measured at the 108.6 mm build, z0 −30.22:
        # −0.0082, −0.2131, −0.5552 on all 12 pairs alike, slope ≈0.23 mm/mm);
        # each probe step deepens by at least 0.1 mm, under the measured 0.205 mm (0.9 mm step) and 0.342 mm (1.5 mm step)
        assert -0.2 < seen[0][k] < 0 and seen[0][k] > seen[1][k] + 0.1 > seen[2][k] + 0.2, (k, [s[k] for s in seen])
