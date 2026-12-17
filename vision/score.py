"""The one rule that says a detection is the ball (#1336): its centre within a tolerance of the truth and,
when a diameter ratio is given, the apparent diameter inside a band of the ball's own. vision/validate.py judges
outliers with an absolute tolerance and no diameter test; bench/detecteval.py judges hits with half a ball's
diameter and the band [2/3, 1.5]. Each passes its own thresholds; neither re-derives the rule.
"""

BAND = (2 / 3, 1.5)  # the apparent diameter's ratio to the ball's: a hit keeps it inside


def is_hit(err_px: float, tol_px: float, ratio: float | None = None, band: tuple[float, float] = BAND) -> bool:
    """The centre error is within tol_px (NaN is not within) and, when a diameter ratio is given,
    the ratio is inside band."""
    return bool(err_px <= tol_px) and (ratio is None or bool(band[0] <= ratio <= band[1]))
