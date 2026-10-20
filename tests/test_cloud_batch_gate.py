"""r5 on v2 wasted a box: a job's GB was fixed when the runner first saw the queue (before anything was learned), a 30 x 1.5 GB job exceeded the budget and ran
alone, and 25 % of the RAM was held back for gates that were not there. Now: the figure is re-made whenever the learned table changes (a measured one beats
the spec's --mem), the batch has the lane's whole share until a gate (tools/cloud-run.sh --lane-prio 0, a marker $CLOUD_STATE/gate.<pid>) is on its way,
then it starts nothing new (what runs, runs) and has the reserve; and the KPI says how long slots idled with work queued and jobs waited for memory.
Stub cloud-run / cloud-up on a fake clock (batch_driver.py)."""

import json
import signal
import subprocess

from batch_driver import Batch, Run


def _box(b, gb=20):  # 20 GB box: the lane's share is 20 x 0.9 x 0.95 = 17.1 GB, the gates' reserve 0.8 of it = 13.68
    (b.tmp / "state" / "mem").write_text(f"{gb}\n")


def _files(b):  # the stub names a job's files after its command, which here is a path: tests/<file>.py
    for d in ("finish.tests", "peak.tests"):
        (b.state / d).mkdir()


def _status(b):
    return dict(kv.split("=") for kv in (b.run_dir() / "status").read_text().split())


def _gb(b):  # the GB per process each started job was sent to the box with (cloud-run --mem), in start order
    return [ln.split()[1] for ln in b.lines() if ln.startswith("M ")]


def test_a_queued_job_is_charged_what_the_table_has_learned_by_the_time_it_starts(tmp_path):
    """Three jobs of one tool, 3 processes each, nothing known: 3 x 2 GB each, two fit (12 of 17.1 GB), the third is held back by MEMORY (6 of 10 slots
    busy). The first one ends reporting 2.4 GB over 3 processes (0.8 a process): the third is re-estimated to 3 x 0.92 and starts at once."""
    b = Batch(tmp_path)
    _box(b)
    _files(b)
    (b.state / "peak.tests" / "test_p.py").write_text("@@SP2 peak_gb=2.40 p=3\n")
    for name in ("test_p.py", "test_p.py#2", "test_p.py#3"):
        b.add("x", 3, 5, f"tests/{name}")
    r = Run(b)
    r.step()
    assert _gb(b) == ["2.00", "2.00"] and "memmb=12000" in (b.run_dir() / "status").read_text()
    r.step(60)  # a minute with a job waiting for memory while slots are free
    r.finish("tests/test_p.py")
    r.step(60)
    assert _gb(b) == ["2.00", "2.00", "0.92"], b.lines()  # re-estimated from the table, not the figure it was given at first sight
    r.finish("tests/test_p.py#2", "tests/test_p.py#3")
    r.drain(dt=60)
    meta = dict(kv.split("=") for kv in (b.run_dir() / "meta").read_text().split())
    assert int(meta["mem_blocked_s"]) >= 120, meta  # two ticks, 60 s each, with slots free and the job held back by memory
    assert int(meta["idle_work_slot_s"]) >= 4 * 120, meta  # 4 slots idle (10 - 6) while the job waited


def test_a_measured_figure_beats_the_specs_mem_which_is_only_the_fallback(tmp_path):
    b = Batch(tmp_path)
    _box(b)
    _files(b)
    (tmp_path / "mem-learned.tsv").write_text("tests/test_m.py\texact\t0.8\n")
    b.add("x", 1, 5, "tests/test_m.py", "out", "--mem", "9")  # measured: 0.92 a process, whatever the spec said
    b.add("y", 1, 5, "a", "out", "--mem", "9")  # nobody has measured it: the spec's 9 GB is the only figure
    r = Run(b)
    r.step()
    assert sorted(_gb(b)) == ["0.92", "9.00"]
    r.finish("a", "tests/test_m.py")
    r.drain()


def test_a_job_the_spec_charges_above_the_budget_runs_beside_others_once_it_is_measured(tmp_path):
    """The r5 shape: 30 x 1.5 GB = 45 GB > the budget made every returning.bench job run alone. A measured 0.8 a process is 30 x 0.92 = 27.6 GB: two fit."""
    b = Batch(tmp_path)
    _box(b, 64)  # 54.7 GB of lane share
    _files(b)
    (tmp_path / "mem-learned.tsv").write_text("tests/test_big.py\texact\t0.8\n")
    (b.tmp / "state" / "vcpu").write_text("32\n")  # 40 slots
    for name in ("test_big.py", "test_big.py#2"):
        b.add("x", 10, 5, f"tests/{name}", "out", "--mem", "6")  # charged 60 GB by the spec alone: above the whole budget
    r = Run(b)
    r.step()
    assert [s[2] for s in b.starts()] == ["tests/test_big.py", "tests/test_big.py#2"], b.lines()  # together
    assert _gb(b) == ["0.92", "0.92"]
    r.finish("tests/test_big.py", "tests/test_big.py#2")
    r.drain()


def test_an_unmeasured_job_charged_above_the_budget_still_runs_alone(tmp_path):
    b = Batch(tmp_path)
    _box(b, 8)  # 6.8 GB
    b.add("big", 4, 5, "big", "out", "--mem", "3")
    b.add("small", 1, 5, "small", "out", "--mem", "1")
    r = Run(b)
    r.step()
    assert [s[2] for s in b.starts()] == ["big"]
    r.finish("big")
    r.step()
    r.finish("small")
    r.drain()


def _gate(b, pid, epoch=1_000_000):  # what tools/cloud-run.sh --lane-prio 0 leaves while it is on its way
    (b.tmp / "state" / f"gate.{pid}").write_text(f"{epoch}\n")


def test_a_live_gate_does_not_hold_the_batch_it_only_narrows_the_memory_to_the_reserve(tmp_path):
    """test:changed runs -m 'not slow and not timing': no timing test needs a quiet box, and five gates each froze new starts for 5-10 min on 2026-10-20 afternoon while
    80 jobs waited. Without SP2_GATE_HOLD_S a live gate (cloud-run --lane-prio 0, $CLOUD_STATE/gate.<pid>) leaves the batch going, within the reserve (0.8 of the share,
    what the gate's workers need): 8 GB each, the first fits 13.68 GB, the second does not until the gate is gone."""
    b = Batch(tmp_path)
    _box(b)
    for name in "abcd":
        b.add("x", 1, 5, name, "out", "--mem", "1")
    sleeper = subprocess.Popen(["sleep", "600"])  # the gate's process
    try:
        r = Run(b)
        r.step()
        st = _status(b)
        assert st["membudgetmb"] == "17100" and st["gates"] == "0" and len(b.starts()) == 4  # all four: nothing held back
        r.finish("a", "b", "c", "d")
        b.add("x", 1, 5, "e", "out", "--mem", "8")
        b.add("x", 1, 5, "f", "out", "--mem", "8")
        _gate(b, sleeper.pid, epoch=1_000_030)
        r.step(30)
        st = _status(b)
        assert st["gates"] == "1" and st["membudgetmb"] == "13680" and len(b.starts()) == 5, st  # e starts under the live gate; f (16 GB) does not fit the reserve
        r.step(30)
        assert len(b.starts()) == 5
        sleeper.send_signal(signal.SIGKILL)
        sleeper.wait()
        r.step(30)  # the gate is gone (its marker's pid is dead): the batch goes on, at the full share
        assert len(b.starts()) == 6 and _status(b)["membudgetmb"] == "17100" and not list((tmp_path / "state").glob("gate.*"))
        r.finish("e", "f")
        r.drain(dt=1)
        meta = dict(kv.split("=") for kv in (b.run_dir() / "meta").read_text().split())
        assert int(meta["gate_held_s"]) == 0, meta  # never held
    finally:
        sleeper.kill()


def test_the_old_hold_comes_back_with_sp2_gate_hold_s(tmp_path):
    """SP2_GATE_HOLD_S > 0: no new job at all for that many seconds of a live gate (the 2026-10-20 behaviour)."""
    b = Batch(tmp_path)
    _box(b)
    b.add("x", 1, 5, "e", "out", "--mem", "1")
    sleeper = subprocess.Popen(["sleep", "600"])
    try:
        _gate(b, sleeper.pid)
        r = Run(b, env={"SP2_GATE_HOLD_S": "900"})
        r.step()
        r.step(60)
        assert b.starts() == [] and _status(b)["gates"] == "1"
        sleeper.kill()
        sleeper.wait()
        r.step(30)
        assert len(b.starts()) == 1
        r.finish("e")
        r.drain(dt=1)
        meta = dict(kv.split("=") for kv in (b.run_dir() / "meta").read_text().split())
        assert int(meta["gate_held_s"]) >= 60, meta
    finally:
        sleeper.kill()


def test_a_gate_that_outstays_the_hold_limit_does_not_starve_the_batch(tmp_path):
    """15 minutes (SP2_GATE_HOLD_S): a hung gate. The batch goes on, within the reserve, and says so."""
    b = Batch(tmp_path)
    _box(b)
    b.add("x", 1, 5, "a", "out", "--mem", "1")
    sleeper = subprocess.Popen(["sleep", "600"])
    try:
        _gate(b, sleeper.pid)  # started at the fake clock's origin
        r = Run(b, env={"SP2_GATE_HOLD_S": "900"})
        r.step()
        assert b.starts() == [] and _status(b)["gates"] == "1"
        r.step(901)
        assert len(b.starts()) == 1 and _status(b)["membudgetmb"] == "13680"
        r.finish("a")
        r.drain()
    finally:
        sleeper.kill()


def test_the_kpi_line_carries_the_waste_the_scheduler_counted(tmp_path):
    b = Batch(tmp_path)
    _box(b)
    _files(b)
    for name in ("test_p.py", "test_p.py#2", "test_p.py#3"):
        b.add("x", 3, 5, f"tests/{name}")  # the third is held by memory until a job ends
    r = Run(b)
    r.step()
    r.step(300)
    r.finish("tests/test_p.py", "tests/test_p.py#2")
    r.step(1)
    r.finish("tests/test_p.py#3")
    out = r.drain()
    k = json.loads((tmp_path / "out" / "kpi.jsonl").read_text().splitlines()[-1])
    assert k["mem_blocked_min"] >= 5.0 and k["idle_with_work_pct"] > 0 and k["gate_held_min"] == 0.0, k
    assert "memory-blocked" in out or "memory-blocked" in (b.summary()).read_text()


def test_a_batch_job_never_goes_to_the_lane_as_a_test_gate_whatever_its_priority(tmp_path):
    """r5: `add --prio gate` mapped to `--lane-prio 0`, which cloud-run turns into $CLOUD_STATE/gate.<pid>: the batch held ALL new starts for 26 minutes for its
    own job (it averaged 10 cores). A batch job is never a pytest gate; lane-prio 0 belongs to test:changed. The order survives: gate first, filler last."""
    b = Batch(tmp_path)
    for prio in ("gate", "urgent", "normal", "filler"):
        b.add("x", 1, 5, prio, "out", "--prio", prio)
    r = Run(b)
    r.step()
    assert len(b.starts()) == 4
    lane = {ln.split()[1] for ln in b.lines() if ln.startswith("L ")}
    assert "0" not in lane and sorted(lane) == ["1", "2", "3", "4"], lane
    r.finish("gate", "urgent", "normal", "filler")
    r.drain()
