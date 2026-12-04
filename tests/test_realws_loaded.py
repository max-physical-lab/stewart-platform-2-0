"""tests/realws.py loaded(): the hang guards of the hub tests stretch with the computer's oversubscription and never shrink (#359)."""

from tests import realws


def test_a_bound_stretches_by_load_over_cores_and_never_below_itself(monkeypatch):
    monkeypatch.setattr(realws.os, "cpu_count", lambda: 8)
    monkeypatch.setattr(realws.os, "getloadavg", lambda: (54.0, 0.0, 0.0))
    assert realws.loaded(150.0) == 150.0 * 54.0 / 8
    monkeypatch.setattr(realws.os, "getloadavg", lambda: (2.0, 0.0, 0.0))
    assert realws.loaded(150.0) == 150.0
