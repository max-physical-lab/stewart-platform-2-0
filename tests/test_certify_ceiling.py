"""The script's speed ceiling a page sends (host/safety/certify.py speed_ceiling): a number or absent; anything else is refused."""

import pytest

from host.safety.certify import speed_ceiling


def test_absent_is_no_ceiling():
    assert speed_ceiling({}) is None and speed_ceiling({"vmax": None}) is None


def test_a_number_is_a_float_ceiling():
    assert speed_ceiling({"vmax": 300}) == 300.0 and speed_ceiling({"vmax": 12.5}) == 12.5


@pytest.mark.parametrize("v", ["300", "fast", True, [300]])
def test_anything_else_is_refused(v):
    with pytest.raises(ValueError, match="vmax must be a number"):
        speed_ceiling({"vmax": v})
