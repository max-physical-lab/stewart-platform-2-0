"""space/depth.py: how deep two parts are into each other (Space.report's signed d)."""

from space.runtime import Space


def test_a_contact_reports_how_deep_it_is():
    """Space.report's d is signed (space/depth.py): pressed down past the R1 stops (contact at
    z ≈ −20.4), each crank_yoke × rod end_plate pair goes deeper with z, from about 0."""
    sp, seen = Space(), []
    try:
        for z in (-20.6, -21.5, -23.0):
            sp.reset()
            seen.append({(p["a"], p["b"]): p["d"] for p in sp.report([0, 0, z, 0, 0, 0])["pairs"] if p["d"] <= 0})
    finally:
        sp.close()
    assert seen[0].keys() == seen[1].keys() == seen[2].keys() and len(seen[0]) == 12
    for k in seen[0]:
        assert -0.2 < seen[0][k] < 0 and seen[0][k] > seen[1][k] + 0.1 > seen[2][k] + 0.2, (k, [s[k] for s in seen])
