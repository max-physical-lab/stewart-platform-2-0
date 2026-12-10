"""host/tools/footprint.py: the hub's process tree's memory (phys_footprint per pid), its roles, and the ceiling's log event."""

import logging
import subprocess
import sys

import psutil
import pytest

from host.base import worker
from host.tools import footprint
from host.tools.footprint import CEILING_MB, HUB_BUDGET_MB, REARM, Watch
from tests.waiting import holds_within

CHILD = "import sys, time; b = bytearray(200 << 20); b[::4096] = b'x' * len(b[::4096]); print('up', flush=True); time.sleep(60)"


def test_the_budget_is_the_users_split_and_the_ceiling_adds_only_the_lazy_workers():
    assert footprint.BUDGET_MB == 1000 and HUB_BUDGET_MB == 500 and HUB_BUDGET_MB < CEILING_MB <= HUB_BUDGET_MB + 700


def test_the_rusage_struct_is_the_systems():
    import ctypes

    assert ctypes.sizeof(footprint._RusageInfoV2) == 160 and footprint._RusageInfoV2.ri_phys_footprint.offset == 16 + 7 * 8


def test_a_childs_footprint_is_read_with_its_role(monkeypatch):
    p = subprocess.Popen([sys.executable, "-c", CHILD], stdout=subprocess.PIPE, text=True)
    try:
        assert p.stdout is not None and p.stdout.readline().strip() == "up"
        monkeypatch.setattr(worker, "children", lambda: {p.pid: "x.y:Z"})
        s = footprint.sample()
        rows = {r["pid"]: r for r in s["processes"]}
        assert rows[psutil.Process().pid]["role"] == "hub" and rows[p.pid]["role"] == "worker x.y:Z"
        assert rows[p.pid]["mb"] >= 190  # (the 200 MB it touched: the system's own number for a process this one may not task_for_pid)
        assert s["total_mb"] == pytest.approx(sum(r["mb"] for r in s["processes"]), abs=0.2) and s["over"] == (s["total_mb"] > CEILING_MB)
    finally:
        p.kill()
        p.wait()


def test_a_process_that_ended_is_left_out_and_a_lazy_worker_is_in_the_tree_only_while_it_lives():
    w = worker.Worker("test_host_worker:Echo", 10, idle=60)
    try:
        assert w.proc is None and all(r["role"] != "worker test_host_worker:Echo" for r in footprint.sample()["processes"])
        w.call("add", 1).result(60)
        assert any(r["role"] == "worker test_host_worker:Echo" for r in footprint.sample()["processes"])
    finally:
        w.close()
    assert all(r["role"] != "worker test_host_worker:Echo" for r in footprint.sample()["processes"])


def _fake(totals):
    it = iter(totals)
    return lambda: {"total_mb": next(it), "processes": [{"pid": 1, "role": "hub", "mb": 1.0}]}


def _said(caplog):
    return [r for r in caplog.records if getattr(r, "event", None) == "footprint_over_ceiling" or "over its ceiling" in r.getMessage()]


def test_crossing_the_ceiling_is_said_once_and_again_only_after_the_repeat_or_a_return(caplog):
    caplog.set_level(logging.WARNING)
    w = Watch(ceiling_mb=100, repeat_s=50, take=_fake([50, 120, 130, 140, 140, 95, 70, 120]))
    w.step(now=0)
    assert _said(caplog) == []
    w.step(now=10)  # crossed
    w.step(now=20)
    w.step(now=30)
    assert len(_said(caplog)) == 1
    w.step(now=65)  # still over after repeat_s: said again
    assert len(_said(caplog)) == 2
    w.step(now=70)  # hovering just under the ceiling is not "back under"
    assert 95 > 100 * REARM and w._over_since is not None
    w.step(now=80)  # 70: under REARM x ceiling
    assert w._over_since is None
    w.step(now=90)  # crossed again
    assert len(_said(caplog)) == 3 and "hub 1" in _said(caplog)[-1].getMessage()


def test_an_under_the_ceiling_tree_says_nothing(caplog):
    caplog.set_level(logging.WARNING)
    w = Watch(ceiling_mb=100, take=_fake([10, 99.9, 99]))
    for t in range(3):
        w.step(now=t)
    assert _said(caplog) == []


def test_the_watch_thread_samples_and_survives_a_failed_sample(caplog):
    caplog.set_level(logging.WARNING)
    calls = []

    def take():
        calls.append(1)
        if len(calls) == 1:
            raise RuntimeError("libproc")
        return {"total_mb": 1.0, "processes": []}

    w = Watch(period_s=0.01, take=take)
    w.start()
    try:
        assert holds_within(lambda: w.last is not None, 10)
    finally:
        w.stop()
    assert any("not sampled" in r.getMessage() for r in caplog.records)


def _growth(caplog):
    return [r for r in caplog.records if "it is growing" in r.getMessage()]


def test_a_rising_floor_is_growth_and_a_transient_is_not(caplog):
    caplog.set_level(logging.WARNING)
    w = Watch(ceiling_mb=10_000, repeat_s=100, window_s=100, growth_mb=50, take=_fake([200, 200, 600, 200] * 3 + [260] * 3 + [265] * 14))
    for i in range(12):  # (three windows' worth of 200 with a 600 MB transient in each: the floor stays 200)
        w.step(now=i * 25)
    assert w.baseline == 200 and _growth(caplog) == []
    for i in range(12, 29):  # the floor climbs to 260, then holds
        w.step(now=i * 25)
    assert len(_growth(caplog)) >= 1 and "60 MB above" in _growth(caplog)[0].getMessage()


def test_the_start_up_climb_before_a_full_window_is_not_growth(caplog):
    caplog.set_level(logging.WARNING)
    w = Watch(ceiling_mb=10_000, window_s=100, growth_mb=50, take=_fake([100, 300, 500, 500]))
    for i in range(4):
        w.step(now=i * 10)
    assert w.baseline is None and _growth(caplog) == []
