"""tests/test_ident_servo.py's other two hidden drives (tests/identcases.py): one gain off at a time."""

import pytest

from tests.identcases import CASES, check_drive, check_kp, solved

pytestmark = pytest.mark.slow
NAMES = ("kv_low", "kp_high")


def test_every_case_is_in_one_of_the_two_files():
    from tests import test_ident_servo

    assert sorted((*NAMES, *test_ident_servo.NAMES)) == sorted(CASES)


@pytest.fixture(scope="module")
def fits():
    return solved(NAMES)


@pytest.mark.parametrize("name", NAMES)
def test_the_drive_is_recovered(name, fits):
    check_drive(name, fits[name])


@pytest.mark.parametrize("name", NAMES)
def test_the_kp_is_recovered(name, fits):
    check_kp(name, fits[name])
