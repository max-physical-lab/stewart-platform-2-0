"""The skip rule (host/cal/skiprule.py, 06 P3.7a): a single still never applies; a non-whole-tooth error is flagged, never applied; a leg that moved
between two agreeing stills is refused; an untrusted still is not judged. Pure."""

import numpy as np
import pytest

from host.cal import skiprule as R


def j(e_deg, rms=0.5, q=(0.0,) * 6, mono=0.0):
    bad = [i for i, e in enumerate(e_deg) if abs(e) >= R.LIMIT]
    return R.Judgement("on", [0.0] * 6, list(e_deg), rms, 20, bad, list(np.radians(q)), mono)


def test_single_still_never_applies():
    one = j([0, 2 * R.TOOTH[0], 0, 0, 0, 0])
    assert R.decide(one, None).action != "apply" and R.decide(None, one).action != "apply"


def test_second_still_must_agree():
    a = j([0, 2 * R.TOOTH[0], 0, 0, 0, 0])
    b = j([0, 2 * R.TOOTH[0], 0, 0, 0, 0], mono=1.0)
    assert R.decide(a, b).action == "apply" and R.decide(a, b).legs == (1,)
    c = j([0, 0, 0, 0, 0, 0])
    assert R.decide(a, c).action != "apply"


def test_non_whole_tooth_refused():
    a = j([0, 1.7, 0, 0, 0, 0])  # 1.7° is neither a whole tooth (1.125°) nor within half a tooth of one
    assert R.teeth(1.7) == 0 and "MOVED" in R.verdict(1.7)
    assert R.decide(a, a).action == "flagged"


def test_moved_between_stills_refused():
    a = j([0, 2 * R.TOOTH[0], 0, 0, 0, 0], q=(0, 0, 0, 0, 0, 0))
    b = j([0, 2 * R.TOOTH[0], 0, 0, 0, 0], q=(0, 0.5, 0, 0, 0, 0), mono=1.0)  # leg 1 moved 0.5° (far past STILL)
    assert R.decide(a, b).action == "flagged"


def test_untrusted_rms_not_judged():
    a = j([0, 2 * R.TOOTH[0], 0, 0, 0, 0], rms=R.TRUST_PX + 1)
    assert R.decide(a, a).action == "untrusted"


def test_a_whole_tooth_is_corrected_to_its_teeth():
    assert R.correction(2 * R.TOOTH[0]) == 2 * R.TOOTH[0]
    assert R.correction(0.2) == 0.0


def test_same_skip_needs_the_same_teeth_on_the_same_legs():
    one, again, other = j([1.1, 0, 0, 0, 0, 0]), j([1.05, 0.1, 0, 0, 0, 0]), j([0, 1.1, 0, 0, 0, 0])
    assert R.same_skip(one, again) and not R.same_skip(one, other)
    assert not R.same_skip(j([1.7, 0, 0, 0, 0, 0]), j([1.7, 0, 0, 0, 0, 0]))  # not whole teeth: never the same skip


def test_all_six_legs_off_is_a_common_mode_not_a_belt():
    """The logged six-leg case (2.4–9.0°): every crank beyond TOL. A common mode (camera, board, frame pose): classified, never proposed."""
    e = [2.36, 3.04, -3.51, -6.49, 8.97, -2.95]
    a, b = j(e), j(e)
    d = R.decide(a, b)
    assert d.action == "global_error" and d.legs == (0, 1, 2, 3, 4, 5)


def test_five_legs_off_is_not_global():
    e = [0.0, 3.04, -3.51, -6.49, 8.97, -2.95]  # leg 0 within TOL: not a common mode (judged on its own)
    assert R.decide(j(e), j(e)).action != "global_error"


def test_the_chance_of_a_tooth_and_the_sigma_source_are_recorded():
    assert R.chance_of_tooth() == pytest.approx(0.8)  # 2·0.45/1.125
    assert "0.11–0.16" in R.SIGMA_SOURCE and "38-still" in R.SIGMA_SOURCE
    assert "P3.10" in R.SIGMA_REDERIVE
