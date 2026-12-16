"""host/calrun/consistency.py (#1120, STPA SC6): the watches' one verdict. `consistent` is the zeros' refusal (no second rule); `age_s` is the
newest agreeing look's, of any watch; `fresh` bounds it by FRESH_S (the rest creep bound: 0.79° of crank at 0.026°/s)."""

from types import SimpleNamespace

from host.calrun import consistency as C


def _verdict():
    now = [0.0]
    return C.Consistency(clock=lambda: now[0]), now, SimpleNamespace(zeros_unverified=None)


def test_no_look_yet_is_not_fresh():
    c, _, m = _verdict()
    assert c.view(m) == {"consistent": True, "age_s": None, "fresh": False, "by": {}}


def test_the_age_is_the_newest_agreeing_look_and_fresh_ends_past_the_bound():
    c, now, m = _verdict()
    c.look(C.CAMERA, True)
    now[0] = 5.0
    c.look(C.IMU, False)  # (a disagreeing look refreshes nothing)
    now[0] = 10.0
    v = c.view(m)
    assert (
        v["age_s"] == 10.0
        and v["fresh"]
        and v["by"] == {"camera": {"agreed": True, "age_s": 10.0}, "imu": {"agreed": False, "age_s": 5.0}}
    )
    now[0] = C.FRESH_S
    assert c.view(m)["fresh"]
    now[0] = C.FRESH_S + 0.1
    assert not c.view(m)["fresh"] and c.view(m)["consistent"]
    c.look(C.IMU, True)
    assert c.view(m)["age_s"] == 0.0 and c.view(m)["fresh"]


def test_doubted_zeros_are_inconsistent_however_fresh_the_looks():
    c, _, m = _verdict()
    c.look(C.CAMERA, True)
    m.zeros_unverified = "legs [2] slipped"
    v = c.view(m)
    assert not v["consistent"] and not v["fresh"] and v["age_s"] == 0.0


def test_the_bound_is_the_rest_creep_bound():
    """A leg creeping at the worst measured rate from an agreeing look reaches E no sooner than FRESH_S."""
    assert C.FRESH_S * C.CREEP_DEG_S <= C.E_CRANK_DEG + 1e-12 and 29.0 < C.FRESH_S < 31.0
