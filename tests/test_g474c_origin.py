"""ORIGIN over the bytes (hwc/motor/wire.py): the live re-zero of a crank turn on the C firmware's app, off and stopped, never on."""

import numpy as np

from host.link.calmodel import Calib
from tests.test_g474c_app import TURN, go, machine, stream
from hwc.motor.linkvocab import NO_TURN


def test_origin_sets_a_cranks_whole_turn_while_off_or_stopped_and_moves_nothing():
    """The live re-zero (hwc/motor/wire.py ORIGIN): each named leg's q becomes (its fraction) + k turns, the drives stand where they were,
    `cfg` is the CRC of the new turns, asking again changes nothing, Enable holds in the new frame; not while on."""
    w, ad, calib, want = machine()
    ad.config(w.p.t, calib)
    go(w, 1.5)
    assert ad.state == "off"
    q0, th0 = np.array(ad.status(w.p.t)["q"]), w.p.theta.copy()
    k = np.floor(q0 / TURN).astype(int) + np.array([1, -2, 0, 0, 3, -1])
    none = NO_TURN
    r = ad.origin(w.p.t, [k[0], k[1], none, none, k[4], k[5]])  # off: ok
    assert r.ok, r.text
    exp = Calib(calib.legmap, calib.sign, (k[0], k[1], calib.turns[2], calib.turns[3], k[4], k[5]), calib.zero)
    exp = Calib(exp.legmap, exp.sign, tuple(int(x) for x in exp.turns), exp.zero)
    assert ad.cfg_crc == exp.config().crc
    go(w, 0.2)
    q1 = np.array(ad.status(w.p.t)["q"])
    assert np.allclose(q1 - q0, np.array([1, -2, 0, 0, 3, -1]) * TURN, atol=1e-6) and np.allclose(
        w.p.theta, th0, atol=1e-6
    )
    assert (
        ad.origin(w.p.t, [k[0], k[1], none, none, k[4], k[5]]).ok and ad.cfg_crc == exp.config().crc
    )  # again: the same
    assert ad.power(w.p.t, 0)  # Enable: holds where it stands
    stream(w, ad, lambda s: q1, 0.4)
    assert ad.state == "on", ad.status(w.p.t)["fault"]
    r = ad.origin(w.p.t, [0] * 6)  # on: no
    assert not r.ok and "not while on" in r.text and ad.cfg_crc == exp.config().crc
    assert np.allclose(w.p.theta, th0, atol=2e-3)
    assert ad.power(w.p.t, 2)
    go(w, 0.3)
    assert ad.state == "stopped" and ad.origin(w.p.t, [k[0] + 1] + [none] * 5).ok  # stopped: ok
    assert (
        not ad.origin(w.p.t, [41] + [none] * 5).ok and not ad.origin(w.p.t, [0, 0, 0, 0, 0, 41]).ok
    )  # (beyond ±40 turns)
