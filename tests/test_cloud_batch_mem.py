"""The batch charges memory, not only slots: every job costs n x its GB per process (its own `add --mem`, else tools/cloud_mem.py's estimate from
measured peaks), the sum stays within the lane's share of the box's RAM (90 % of what the kernel shows), the jobs go to the box's lane with
that GB and a lane priority (a gate first). Stub cloud-run / cloud-up on a fake clock (batch_driver.py)."""

from batch_driver import Batch, Run


def _box(b, gb):
    (b.tmp / "state" / "mem").write_text(f"{gb}\n")


def test_memory_holds_a_job_back_though_slots_are_free(tmp_path):
    """20 GB box: the batch may hold 20 x 0.9 x 0.95 = 17.1 GB. Three jobs of 2 processes x 3 GB = 6 GB each: two fit (12 GB), the third waits
    with 6 of 10 slots busy and 4 free."""
    b = Batch(tmp_path)
    _box(b, 20)
    for name in "abc":
        b.add(name, 2, 5, name, "out", "--mem", "3")
    r = Run(b)
    r.step()
    assert [s[2] for s in b.starts()] == ["a", "b"]
    assert "busy=4 slots=10" in (b.run_dir() / "status").read_text() and "memmb=12000 membudgetmb=17100" in (b.run_dir() / "status").read_text()
    r.finish("a")
    r.step()
    assert [s[2] for s in b.starts()] == ["a", "b", "c"]
    r.finish("b", "c")
    r.drain()
    assert b.exit_codes() == {"j1": "0", "j2": "0", "j3": "0"}


def test_a_job_larger_than_the_budget_runs_alone_not_never(tmp_path):
    b = Batch(tmp_path)
    _box(b, 8)  # 5.4 GB budget
    b.add("big", 4, 5, "big", "out", "--mem", "3")  # 12 GB
    b.add("small", 1, 5, "small", "out", "--mem", "1")
    r = Run(b)
    r.step()
    assert [s[2] for s in b.starts()] == ["big"]  # alone: the small one does not join a job that already exceeds the budget
    r.finish("big")
    r.step()
    assert [s[2] for s in b.starts()] == ["big", "small"]
    r.finish("small")
    r.drain()


def test_an_unknown_ram_does_not_limit_memory(tmp_path):
    b = Batch(tmp_path)  # no mem file
    for name in "abcd":
        b.add(name, 2, 5, name, "out", "--mem", "50")
    r = Run(b)
    r.step()
    assert len(b.starts()) == 4
    r.finish("a", "b", "c", "d")
    r.drain()


def test_the_job_goes_to_the_box_with_its_gb_and_a_lane_priority_gate_first(tmp_path):
    b = Batch(tmp_path)
    b.add("g", 1, 5, "g", "out", "--prio", "gate", "--mem", "2.5")
    b.add("f", 1, 5, "f", "out", "--prio", "filler")
    b.add("n", 1, 5, "n")
    r = Run(b, env={"SP2_MEM_DEFAULT_GB": "4"})  # a job with no --mem and nothing measured: the estimate's default
    r.step()
    got = {s[2]: s for s in b.starts()}
    assert set(got) == {"g", "f", "n"}
    assert sorted(ln.split()[1] for ln in b.lines() if ln.startswith("M ")) == ["2.50", "4.00", "4.00"]
    assert sorted(ln.split()[1] for ln in b.lines() if ln.startswith("L ")) == ["1", "3", "4"]  # gate 1, normal 3, filler 4 (4 - the queue's number): never 0, that is the test gates'
    r.finish("g", "f", "n")
    r.drain()


def test_a_measured_peak_in_a_job_log_teaches_the_next_job_of_that_kind(tmp_path):
    """The box's job.sh ends a log with `@@SP2 peak_gb=<GB> p=<processes>`; the batch learns it (tools/cloud_mem.py): 6 GB over 2 processes is
    3 GB a process, so the next job of that file is charged 3 x 1.15 = 3.45 GB instead of the default."""
    b = Batch(tmp_path)
    (b.state / "finish.tests").mkdir()  # (the stub names a job's files after its command, here a path)
    (b.state / "peak.tests").mkdir()
    (b.state / "peak.tests" / "test_p.py").write_text("@@SP2 peak_gb=6.00 p=2\n")
    b.add("a", 2, 5, "tests/test_p.py")
    b.add("b", 2, 5, "tests/test_p.py")
    assert b.sh("hold", "j2").returncode == 0  # (not seen by the scheduler until released: its estimate is made then)
    r = Run(b, "--follow", "5")
    r.step()
    r.finish("tests/test_p.py")
    r.step()
    assert (tmp_path / "mem-learned.tsv").read_text().split() == ["tests/test_p.py", "exact", "3"]
    assert b.sh("release", "j2").returncode == 0
    r.step()
    r.until(lambda: len(b.ev("M")) == 2, "the second start")
    assert [ln.split()[1] for ln in b.lines() if ln.startswith("M ")] == ["2.00", "3.45"]  # first job: nothing measured yet, the 2 GB default
    r.finish("tests/test_p.py")
    r.drain(dt=60)  # (--follow: the clock runs the waiting minutes out)


def test_a_head_that_fits_the_slots_but_not_the_memory_still_gets_the_box(tmp_path):
    """The r5 stall (10-20): a 24-wide head fit the 40 slots beside the running n=8 jobs but not the memory, so the reservation saw
    room (busy + 8 + 24 <= 40) and let each ended n=8 be replaced: 2 jobs ran for hours, the head never. The reservation now holds
    the head's memory too: an n=8 that would keep it out waits, and the head starts once the memory is free.
    20 GB box: 17.1 GB budget; n=8 x 0.5 GB = 4 GB, head n=24 x 0.6 GB = 14.4 GB (fits only with no n=8 running)."""
    b = Batch(tmp_path)
    _box(b, 20)
    for i in range(6):
        b.add("n8", 8, 10, f"n8-{i}", "out", "--mem", "0.5")
    b.add("wide", 24, 5, "wide", "out", "--mem", "0.6")
    r = Run(b, "--slots", "40")
    r.step()
    r.step()
    r.step()  # four n=8 hold 16 GB; the wide job has not fit for 2+ ticks: it is the head
    assert [s[2] for s in b.starts()] == [f"n8-{i}" for i in range(4)]
    r.finish("n8-0", "n8-1", "n8-2")
    r.step()  # busy 8, 4 GB: the slots would take an n=8 beside the head, the memory would not take the head beside it
    assert [s[2] for s in b.starts()] == [f"n8-{i}" for i in range(4)], b.starts()
    r.finish("n8-3")
    r.step()
    assert b.starts()[4][2] == "wide", b.starts()
    r.drain(finishing=True)
    assert sorted(b.exit_codes().values()) == ["0"] * 7


def test_a_failed_run_does_not_teach_its_peak(tmp_path):
    """A job that dies at startup peaks low; learning that would charge the next run of its kind ~0 (r5, 10-20). Only exit 0 teaches."""
    b = Batch(tmp_path)
    (b.state / "finish.tests").mkdir()  # (the stub names a job's files after its command, here a path)
    (b.state / "peak.tests").mkdir()
    (b.state / "peak.tests" / "test_p.py").write_text("@@SP2 peak_gb=0.10 p=2\n")
    b.add("a", 2, 5, "tests/test_p.py")
    r = Run(b)
    r.step()
    r.finish("tests/test_p.py", rc=1)
    r.drain()
    assert not (tmp_path / "mem-learned.tsv").exists() or "tests/test_p.py" not in (tmp_path / "mem-learned.tsv").read_text()
