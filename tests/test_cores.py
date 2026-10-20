"""space/cores.py: a parallel job's process count, the idle cores up to SP2_WORKERS (else 2)."""

import pytest

from space import cores


def test_the_count_is_the_idle_cores_up_to_the_cap(monkeypatch):
    monkeypatch.setattr(cores.os, "cpu_count", lambda: 8)
    monkeypatch.setattr(cores.psutil, "cpu_percent", lambda w: 25.0)  # 6 idle
    monkeypatch.delenv("SP2_WORKERS", raising=False)
    monkeypatch.delenv("SP2_LANE_GRANT", raising=False)
    assert cores.workers() == 2  # the laptop's cap
    monkeypatch.setenv("SP2_WORKERS", "8")
    assert cores.workers() == 6
    monkeypatch.setattr(cores.psutil, "cpu_percent", lambda w: 100.0)
    assert cores.workers() == 1  # a busy machine: one, never none
    monkeypatch.setenv("SP2_LANE_GRANT", "1")
    assert cores.workers() == 8  # a lane's grant: its slots are reserved, whoever else is busy


@pytest.mark.parametrize("v", ["0", "all", "-2"])
def test_a_cap_that_is_not_a_count_is_refused(monkeypatch, v):
    monkeypatch.setenv("SP2_WORKERS", v)
    with pytest.raises(ValueError, match="SP2_WORKERS"):
        cores.workers()
