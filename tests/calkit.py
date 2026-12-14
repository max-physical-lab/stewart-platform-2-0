"""Calibration-test builders shared by the files that record steps into a CalFile."""

from host.cal.calfile import Outcome


def ok(**kw) -> Outcome:
    """An Outcome whose one check passed (carrying `sections`, `meta`... through)."""
    o = Outcome(**kw)
    o.check("x", 1, "== 1", True)
    return o
