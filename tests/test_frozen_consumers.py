"""The camera daemon has no dependency on the retired legs daemon."""

from tests.test_legs_retired import LEGSD_PORT


def test_no_consumer_reaches_the_legs_daemon():
    import vision.camd as camd

    retired = LEGSD_PORT  # the legs daemon's port (its one statement: tests/test_legs_retired.py)
    for m in (camd,):
        src = open(m.__file__ or "").read()
        assert f":{retired}" not in src and "ctl/status.txt" not in src and "legs_status" not in src, m.__name__
