"""The script's speed ceiling a page sends (host/safety/certify.py speed_ceiling): a finite number >= 0 or absent; anything else is refused."""

import pytest

from host.safety.admission import speed_ceiling


def test_absent_is_no_ceiling():
    assert speed_ceiling({}) is None and speed_ceiling({"vmax": None}) is None


def test_a_number_is_a_float_ceiling():
    assert speed_ceiling({"vmax": 300}) == 300.0 and speed_ceiling({"vmax": 12.5}) == 12.5


@pytest.mark.parametrize("v", ["300", "fast", True, [300], -1, -0.5, float("nan"), float("inf")])
def test_anything_else_is_refused(v):
    with pytest.raises(ValueError, match="vmax must be a finite number"):
        speed_ceiling({"vmax": v})


def test_zero_is_the_host_ceiling_and_passes_through_as_zero():
    assert speed_ceiling({"vmax": 0}) == 0.0  # scriptmath.speed maps 0 to the ceiling
