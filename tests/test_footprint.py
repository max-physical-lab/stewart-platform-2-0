"""host/tools/footprint.py: the hub's process tree's memory (phys_footprint per pid), its roles, and the ceiling's log event."""

import logging
import subprocess
import sys

import psutil
import pytest

from host.base import worker
from host.tools import footprint
from host.tools.footprint import REARM, Watch
from tests.waiting import holds_within

CHILD = "import sys, time; b = bytearray(200 << 20); b[::4096] = b'x' * len(b[::4096]); print('up', flush=True); time.sleep(60)"


def test_the_limits_are_the_users_for_the_two_hubs_together_and_there_is_no_per_hub_share():
    assert footprint.BUDGET_MB == 1000 and footprint.HEAVY_MB == 1500
    assert not hasattr(footprint, "CEILING_MB") and not hasattr(
        footprint, "HUB_BUDGET_MB"
    )  # (halves of the limits were no one's number: #621)


def test_the_rusage_struct_is_the_systems():
    import ctypes

    assert (
        ctypes.sizeof(footprint.RusageInfoV2) == 160 and footprint.RusageInfoV2.ri_phys_footprint.offset == 16 + 7 * 8
    )


def test_a_childs_footprint_is_read_with_its_role(monkeypatch):
    p = subprocess.Popen([sys.executable, "-c", CHILD], stdout=subprocess.PIPE, text=True)
    try:
        assert p.stdout is not None and p.stdout.readline().strip() == "up"
        monkeypatch.setattr(worker, "children", lambda: {p.pid: "x.y:Z"})
        s = footprint.sample()
        rows = {r["pid"]: r for r in s["processes"]}
        assert rows[psutil.Process().pid]["role"] == "hub" and rows[p.pid]["role"] == "worker x.y:Z"
        assert (
            rows[p.pid]["mb"] >= 190
        )  # (the 200 MB it touched: the system's own number for a process this one may not task_for_pid)
        assert s["total_mb"] == pytest.approx(
            sum(r["mb"] for r in s["processes"]), abs=0.2
        )  # (a tree alone is not "over": the limits are the hubs' together)
        assert not {"over", "ceiling_mb", "budget_mb"} & s.keys()
    finally:
        p.kill()
        p.wait()


def test_a_process_that_ended_is_left_out_and_a_lazy_worker_is_in_the_tree_only_while_it_lives():
    w = worker.Worker("test_host_worker:Echo", 10, idle=60)
    try:
        assert w.proc is None and all(
            r["role"] != "worker test_host_worker:Echo" for r in footprint.sample()["processes"]
        )
        w.call("add", 1).result(60)
        assert any(r["role"] == "worker test_host_worker:Echo" for r in footprint.sample()["processes"])
    finally:
        w.close()
    assert all(r["role"] != "worker test_host_worker:Echo" for r in footprint.sample()["processes"])


def _fake(totals):
    it = iter(totals)
    return lambda: {"total_mb": next(it), "processes": [{"pid": 1, "role": "hub", "mb": 1.0}]}


def _said(caplog):
    return [
        r
        for r in caplog.records
        if getattr(r, "event", None) == "footprint_over_ceiling" or "over their ceiling" in r.getMessage()
    ]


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
    assert 95 > 100 * REARM and w.over_since is not None
    w.step(now=80)  # 70: under REARM x ceiling
    assert w.over_since is None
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
    w = Watch(
        ceiling_mb=10_000,
        repeat_s=100,
        window_s=100,
        growth_mb=50,
        take=_fake([200, 200, 600, 200] * 3 + [260] * 3 + [265] * 14),
    )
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


def test_the_limit_is_for_the_two_trees_together_and_a_sibling_that_does_not_answer_is_named(caplog):
    caplog.set_level(logging.WARNING)
    seq: list[dict[str, float | None]] = [{"sim": 400.0}, {"sim": 400.0}, {"sim": None}]
    peers = iter(seq)
    w = Watch(ceiling_mb=1000, repeat_s=5, take=_fake([500, 700, 1100]), peers=lambda: next(peers))
    w.step(now=0)  # 900 together
    assert _said(caplog) == [] and w.together_mb == 900
    w.step(now=10)  # 1100 together: neither tree is over half of 1000, the sum is over
    said = _said(caplog)
    assert (
        len(said) == 1
        and "1100 MB together" in said[0].getMessage()
        and "this hub 700, sim 400" in said[0].getMessage()
    )
    w.step(
        now=20
    )  # the sibling does not answer: the sum is this tree alone (1100, over), and the line says which one was not read
    assert w.together_mb == 1100 and "sim not read" in _said(caplog)[-1].getMessage()


def test_a_sibling_that_is_not_reachable_reads_none_and_the_peers_are_by_name():
    assert footprint.peer_total("http://127.0.0.1:9", timeout=0.2) is None  # (the discard port: refused)
    assert footprint.peers_of({"sim": "x", "real": "y"}, read=lambda o: {"x": 1.5, "y": None}[o])() == {
        "sim": 1.5,
        "real": None,
    }


def test_a_combined_floor_over_the_idle_limit_is_said_and_a_transient_is_not(caplog):
    caplog.set_level(logging.WARNING)
    totals = [300, 300, 900, 300] * 3 + [450] * 6
    w = Watch(
        ceiling_mb=10_000,
        repeat_s=100,
        window_s=100,
        growth_mb=10_000,
        idle_mb=500,
        take=_fake(totals),
        peers=lambda: {"sim": 100.0},
    )
    idle = lambda: [r for r in caplog.records if "idle limit" in r.getMessage()]
    for i in range(12):  # (a 900 MB transient in each window: the floor, 400 together, stays under 500)
        w.step(now=i * 25)
    assert idle() == []
    for i in range(12, 18):  # the floor rises to 550 together
        w.step(now=i * 25)
    assert len(idle()) >= 1 and "550 MB" in idle()[0].getMessage()


def test_the_latest_sample_is_taken_once_by_whoever_asks_before_the_thread_has_one():
    taken = []

    def take():
        taken.append(1)
        return {"total_mb": float(len(taken)), "processes": []}

    w = Watch(take=take)
    assert [w.latest()["total_mb"] for _ in range(5)] == [1.0] * 5 and len(taken) == 1
    w.step()  # (the thread's sample replaces it)
    assert w.latest()["total_mb"] == 2.0
