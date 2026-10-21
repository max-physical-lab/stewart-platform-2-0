"""tools/cloud_kpi.py: the KPI of a batch from what it leaves behind (job files, queue journal, sampler usage), on a synthetic batch whose
numbers are worked out by hand, and the batch's own finish writing the line and the summary block."""

import importlib.util
import json
import sys
from pathlib import Path

from batch_driver import ROOT, Batch, Run

spec = importlib.util.spec_from_file_location("cloud_kpi", ROOT / "tools" / "cloud_kpi.py")
assert spec and spec.loader
kpi = importlib.util.module_from_spec(spec)
sys.modules["cloud_kpi"] = kpi
spec.loader.exec_module(kpi)

T = 1_000_000


def _batch(tmp: Path, *, journal=True, usage=True):
    """1 h on 8 vCPU (10 slots). A: n=5, done, 0-1800 s. B: n=5, failed, 600-2400 s (queued at 0, so it waited 600 s behind
    nothing it needed: 5 slots idle while it was pending). Overhead of A: ship 60 setup 20 publish 30 back 40."""
    d = tmp / "batch-20261020T000000Z"
    d.mkdir()
    (d / "meta").write_text(f"t_start={T}\nt_end={T + 3600}\nnvcpu=8\nslots=10\nrate=0.5\nqueue={tmp / 'q'}\n")
    for jid, t0, wall, rc, st in (("a", T, 1800, 0, "done"), ("b", T + 600, 1800, 1, "failed")):
        (d / f"{jid}.t0").write_text(f"{t0}\n")
        (d / f"{jid}.exit").write_text(f"{rc} {wall} {st}\n")
        (d / f"{jid}.log").write_text("work\n")
    (d / "a.log").write_text("work\n@@SP2 setup=20\n@@SP2 publish=30\n@@SP2 times boot=0 ship=60 job=1700 back=40\n")
    (d / "starts").write_text("a 5 cmd busy=5\nb 5 cmd busy=10\n")
    if journal:
        (tmp / "q.journal").write_text(f"{T - 100}\tadd\ta\tme\tsha\t5\t30\t-\tcmd\t/d\t1\t-\t-\n{T}\tadd\tb\tme\tsha\t5\t30\t-\tcmd\t/d\t1\t-\t-\n")
    u = tmp / "usage.jsonl"
    if usage:  # 4 of 8 cores busy the whole time, 20 of 62 GB at the peak
        u.write_text("".join(json.dumps({"t": T + i * 600, "cores": 4.0, "ncpu": 8, "mem": 10 + i * 2 if i < 6 else 10, "memtot": 62.0}) + "\n" for i in range(7)))
    return d, u


def test_the_numbers_of_a_synthetic_batch(tmp_path):
    d, u = _batch(tmp_path)
    k = kpi.analyze(d, usage=[str(u)])
    assert (k["box_h"], k["bought_vcpu_h"], k["cost_usd"]) == (1.0, 8.0, 0.5)
    assert (k["done"], k["failed"], k["useful_pct"], k["failed_pct"]) == (1, 1, 25.0, 25.0)  # the box burned 4 vCPU·h; a and b held 2.5 slot·h each
    assert k["slot_use_pct"] == 50.0 and k["low_busy_pct"] == 33.3  # nothing at all from 2400 s to the end
    assert k["starved_pct"] == 8.3  # 600 s with b waiting and 5 of 10 slots idle
    assert (k["queue_wait_mean_s"], k["queue_wait_max_s"]) == (350, 600)  # a: 100 s, b: 600 s
    assert k["overhead_s"] == {"boot": 0, "ship": 60, "setup": 20, "publish": 30, "back": 40}
    assert k["overhead_pct"] == 2.6 and k["cpu_busy_pct"] == 50.0 and k["peak_mem_gb"] == 20.0
    assert k["usd_per_useful_vcpu_h"] == 0.25 and k["tail_s"] == 3000
    assert k["top_waste"]["name"] == "no_work"  # 50 % of the slots held by nobody beats 31 % failed
    assert "top waste: no_work" in kpi.text(k)


def test_useful_is_never_more_than_the_box_when_the_slots_outrun_it(tmp_path):
    """r5 read useful 183 % of the box: n x wall of 96 time-sliced slots on 32 vCPU. The box's CPU is what is shared out."""
    d, u = _batch(tmp_path)
    (d / "starts").write_text("a 40 cmd busy=40\nb 40 cmd busy=80\n")  # 80 slots on 8 vCPU
    k = kpi.analyze(d, usage=[str(u)])
    assert k["useful_pct"] + k["failed_pct"] <= k["cpu_busy_pct"] + 0.1 and k["useful_pct"] == 25.0
    u.write_text("")
    k = kpi.analyze(d, usage=[str(u)])  # no CPU samples: the slot-time scaled down to the box
    assert k["useful_pct"] + k["failed_pct"] <= 100.1


def test_an_old_batch_without_meta_journal_or_overhead_lines_still_replays(tmp_path):
    d, u = _batch(tmp_path, journal=False)
    (d / "meta").unlink()
    (d / "starts").unlink()
    (tmp_path / "q.tsv").write_text("a\tme\tsha\t5\t30\t-\tcmd\t/d\nb\tme\tsha\t5\t30\t-\tcmd\t/d\n")
    k = kpi.analyze(d, queue=str(tmp_path / "q"), usage=[str(u)], vcpu=8)
    assert k["done"] == 1 and k["failed"] == 1 and k["nvcpu"] == 8 and k["slots"] == 10  # n from the old tsv, slots = 1.25 x vCPU
    assert k["queue_wait_mean_s"] is None and k["starved_pct"] is None  # nobody recorded when they were queued


def test_a_running_job_counts_up_to_the_end_of_the_window(tmp_path):
    d, _ = _batch(tmp_path)
    (d / "b.exit").unlink()
    k = kpi.analyze(d, usage=[])
    assert k["done"] == 1 and k["failed"] == 0 and k["cpu_busy_pct"] is None and k["peak_mem_gb"] is None


def test_a_batch_run_writes_its_kpi_line_and_the_summary_block(tmp_path):
    b = Batch(tmp_path)
    b.add("a", 2, 5, "a")
    run = Run(b)
    run.step()
    run.finish("a")
    out = run.drain()
    assert "top waste:" in out
    line = json.loads((tmp_path / "out" / "kpi.jsonl").read_text().splitlines()[-1])
    assert line["done"] == 1 and line["nvcpu"] == 8 and line["jobs"] == 1 and line["top_waste"]["name"]
    assert "KPI: box" in b.summary().read_text() and (b.run_dir() / "meta").exists()


def test_the_schedulers_own_cpu_readings_and_its_over_the_slots_starts_are_in_the_kpi(tmp_path):
    """cpu.log is "<t> <busy> <total>" jiffies: the mean busy share is the counters' growth (here 4/8, 8/8, a reading that went back = the box restarted and is
    skipped, 3/8 of the cores: 1500 of 2400 jiffies = 62.5 %), not the dashboard's sampler; meta carries the count of starts over the slots."""
    d, u = _batch(tmp_path)
    (d / "meta").write_text((d / "meta").read_text() + "over_starts=3\n")
    rows = [(T, 0, 0), (T + 10, 400, 800), (T + 20, 1200, 1600), (T + 30, 5, 10), (T + 40, 305, 810)]
    (d / "cpu.log").write_text("".join(f"{t} {b} {c}\n" for t, b, c in rows))
    k = kpi.analyze(d, usage=[str(u)])
    assert k["over_starts"] == 3 and k["meas_busy_pct"] == 62.5
    assert "starts over the slots 3" in kpi.text(k) and "CPU busy as measured 62.5%" in kpi.text(k)
    (d / "cpu.log").unlink()
    (d / "meta").write_text((d / "meta").read_text().replace("over_starts=3\n", ""))
    k = kpi.analyze(d, usage=[str(u)])  # an old batch: nothing measured, nothing counted
    assert k["over_starts"] is None and k["meas_busy_pct"] is None and "starts over the slots n/a" in kpi.text(k)


def test_the_preemptible_tiers_starts_kills_and_lost_work_are_in_the_kpi(tmp_path):
    """meta: opp_starts / opp_kills / opp_stops and opp_lost_s = n x elapsed of the runs the box took back (here 7200 vCPU·s = 2 vCPU·h)."""
    d, u = _batch(tmp_path)
    (d / "meta").write_text((d / "meta").read_text() + "opp_starts=5\nopp_kills=2\nopp_stops=1\nopp_lost_s=7200\n")
    k = kpi.analyze(d, usage=[str(u)])
    assert (k["opp_starts"], k["opp_kills"], k["opp_stops"], k["opp_lost_vcpu_h"]) == (5, 2, 1, 2.0)
    assert "opportunistic starts 5, killed 2 (stopped by us 1), lost 2.0 vCPU·h" in kpi.text(k)
    (d / "meta").write_text((d / "meta").read_text().replace("opp_starts=5\n", ""))  # (an old batch)
    k = kpi.analyze(d, usage=[str(u)])
    assert k["opp_starts"] is None and "opportunistic starts n/a" in kpi.text(k)
