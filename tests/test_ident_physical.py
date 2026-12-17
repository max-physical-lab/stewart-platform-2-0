"""A non-physical drive fit is an error, not a value (ident/servo.py `physical`, #1293). The HEAD fit at ceiling scale 1.0 gave kv -641 and
J0 -7.8e-6 (jobdesk 28793), and the simulator then failed on the candidate built from it (NaN targets at boot)."""

import pytest

from ident.servo import physical


def test_a_physical_drive_passes():
    physical(450.4, 389.0, 1.28e-5, 3.5e-3)


@pytest.mark.parametrize(
    "kp, kv, j0, td",
    [
        (450.4, 389.0, -7.76e-6, 3.5e-3),  # the HEAD fit's J0 (28793)
        (450.4, -641.2, 1.28e-5, 3.5e-3),  # the HEAD fit's kv (28793)
        (0.0, 389.0, 1.28e-5, 3.5e-3),
        (450.4, 389.0, 1.28e-5, 0.0),
        (450.4, 389.0, 1.28e-5, float("nan")),
    ],
)
def test_a_non_physical_drive_is_an_error(kp, kv, j0, td):
    with pytest.raises(ValueError, match="non-physical fit"):
        physical(kp, kv, j0, td)
