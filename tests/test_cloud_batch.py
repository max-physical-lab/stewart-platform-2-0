"""tools/cloud-batch.sh against stub cloud-run.sh / cloud-up.sh: LPT order, the slot cap, one --down at the end, a stalled job killed,
the summary and the done file, late adds, --follow, --dir. No AWS and no timers (the last test runs the real clock): batch_driver.py runs the scheduler tick by tick on a
fake clock and ends the stub jobs on the test's word, so the result does not depend on CPU load (the merge gate runs at -n 32).
The box side (lease, a box that went away, wide jobs, ids) is test_cloud_batch_box.py."""

import re
import signal
import subprocess

from batch_driver import ROOT, T0, Batch, Run


def test_add_resolves_ref_and_list_reports(tmp_path):
    b = Batch(tmp_path)
    b.add("a", 4, 10, "a")
    b.add("b", 8, 30, "b")
    sha = subprocess.run(["git", "rev-parse", "HEAD"], capture_output=True, text=True, cwd=ROOT).stdout.strip()
    rows = b.events_of("add")  # ts add id owner sha n est paths cmd dir prio mem assets
    assert [r[2] for r in rows] == ["j1", "j2"] and rows[0][4] == sha and rows[0][10] == "1" and rows[0][12] == "-"
    out = b.sh("list").stdout
    assert out.index("j2") < out.index("j1")  # longest first
    assert "total 280 vCPU·min" in out and "10 slots" in out


def test_run_refuses_an_empty_queue(tmp_path):
    b = Batch(tmp_path)
    r = b.sh("run")
    assert r.returncode == 1 and "empty" in r.stderr and not b.lines()


def test_lpt_order_slot_cap_down_once_and_summary(tmp_path):
    b = Batch(tmp_path)
    # 10 slots. LPT: b (6, est 40) first; c (6, est 30) can't fit beside it -> d (4, est 20) fills the gap; a (4) waits.
    for owner, n, est, cmd in (("a", 4, 5, "a"), ("b", 6, 40, "b"), ("c", 6, 30, "c"), ("d", 4, 20, "fail")):
        b.add(owner, n, est, cmd)
    r = Run(b)
    r.step()
    assert [s[0] for s in b.starts()] == ["j2", "j4"]  # the LPT head, then the job that fits the gap
    r.exited("fail")
    r.step()  # d is recorded failed (7); a fits beside b, c (6) still does not
    assert [s[0] for s in b.starts()] == ["j2", "j4", "j1"]
    r.finish("a", "b")
    r.step()  # c fits now
    assert [s[0] for s in b.starts()] == ["j2", "j4", "j1", "j3"]
    r.finish("c")
    out = r.drain()
    assert "cloud-batch: summary" in out
    assert max(int(s[3].split("=")[1]) for s in b.starts()) <= 10
    assert b.ups() == ["up", "up --down"]
    text = b.summary().read_text()
    for jid in ("j1", "j2", "j3", "j4"):
        assert re.search(rf"\| {jid} \|", text)
    assert "vCPU·h bought" in text and "used (sum" in text and "spend ~$" in text
    assert b.exit_codes() == {"j1": "0", "j2": "0", "j3": "0", "j4": "7"}
    assert len(b.done()) == 4 and "queue empty" in b.sh("list").stdout
    assert (b.summary().parent / b.summary().stem / "sar.txt").read_text().strip() == "sar stub"


def test_a_silent_job_is_killed_and_the_batch_goes_on(tmp_path):
    b = Batch(tmp_path)
    b.add("a", 2, 50, "stall")
    b.add("b", 2, 1, "b")
    r = Run(b, env={"SP2_BATCH_STALL_S": "30"})
    r.step()
    r.finish("b")
    r.step(10)
    r.drain(dt=10)  # the stalled job's log stops growing; 30 fake seconds later it is killed
    assert r.t >= T0 + 30 and {d[0]: (d[8], d[10]) for d in b.done()} == {"j1": ("124", "stalled"), "j2": ("0", "done")}
    assert b.ups() == ["up", "up --down"]


def test_keep_skips_down_and_drops_the_lease(tmp_path):
    b = Batch(tmp_path)
    b.add("a", 2, 1, "a")
    r = Run(b, "--keep")
    r.step()
    r.finish("a")
    r.drain()
    assert b.ups() == ["up"] and any(ln.startswith("up --release batch-") for ln in b.lines())


def test_interrupt_kills_children_summarises_and_downs(tmp_path):
    b = Batch(tmp_path)
    b.add("a", 2, 50, "a")
    r = Run(b)
    r.step()
    out = r.terminate()
    assert r.p.returncode == 130 and "summary" in out
    assert b.ups() == ["up", "up --down"]
    assert "killed" in b.summary().read_text()
    assert "j1" in b.sh("list").stdout and not b.done()  # an interrupted job stays queued


def test_a_handoff_ends_the_jobs_but_leaves_the_box_up(tmp_path):
    """USR1 (a restart onto new scheduler code): the jobs end and stay queued as on an interrupt, the lease is dropped, the box stays up."""
    b = Batch(tmp_path)
    b.add("a", 2, 50, "a")
    r = Run(b)
    r.step()
    r.p.send_signal(signal.SIGUSR1)
    out = r.out()
    assert r.p.returncode == 130 and "summary" in out
    assert b.ups() == ["up"] and any(ln.startswith("up --release batch-") for ln in b.lines())
    assert "j1" in b.sh("list").stdout and not b.done()


def test_a_job_added_mid_run_is_scheduled_without_follow(tmp_path):
    b = Batch(tmp_path)
    b.add("a", 2, 5, "a")
    r = Run(b)
    r.step()
    b.add("b", 2, 5, "b")  # the run is going: the scheduler re-reads the queue
    r.finish("a")
    r.step()
    r.finish("b")
    out = r.drain()
    assert [s[0] for s in b.starts()] == ["j1", "j2"] and b.exit_codes() == {"j1": "0", "j2": "0"}, out
    assert b.ups() == ["up", "up --down"]
    assert "| j2 |" in b.summary().read_text()  # the summary lists late jobs too


def test_follow_waits_for_new_jobs_then_ends(tmp_path):
    b = Batch(tmp_path)
    b.add("a", 2, 5, "a")
    r = Run(b, "--follow", "2", env={"SP2_BATCH_MIN_S": "1"})  # "2 minutes" = 2 fake seconds
    r.step()
    r.finish("a")
    assert r.step() and r.step(1)  # drained at t0, and 1 s later still waiting
    b.add("b", 2, 5, "b")
    r.step()
    r.finish("b")
    assert r.step()  # drained again: the wait restarts here
    assert r.step(1)  # 1 s into it
    assert not r.step(1)  # 2 s: over
    assert [s[0] for s in b.starts()] == ["j1", "j2"] and b.ups() == ["up", "up --down"]


def test_follow_on_an_empty_queue_waits_for_the_first_job_before_booting(tmp_path):
    b = Batch(tmp_path)
    r = Run(b, "--follow", "5", env={"SP2_BATCH_MIN_S": "1"})
    r.until(lambda: (r.dir / "done.1").exists(), "the first wait")
    r.n = 1
    assert b.lines() == []  # nothing booted for an empty queue
    b.add("a", 2, 5, "a")
    r.step()
    r.finish("a")
    r.drain(dt=1)
    assert b.ups() == ["up", "up --down"]


def test_dir_is_the_jobs_cwd_and_the_ref_resolves_there(tmp_path):
    repo = (tmp_path / "other").resolve()
    repo.mkdir()
    git = ["git", "-C", str(repo), "-c", "user.name=t", "-c", "user.email=t@t"]
    subprocess.run([*git, "init", "-q"], check=True)
    subprocess.run([*git, "commit", "-q", "--allow-empty", "-m", "x"], check=True)
    sha = subprocess.run([*git, "rev-parse", "HEAD"], capture_output=True, text=True).stdout.strip()
    b = Batch(tmp_path)
    r = b.sh("add", "--dir", str(repo / "."), "a", "HEAD", "2", "5", "out", "a")
    assert r.returncode == 0, r.stderr
    b.add("b", 2, 4, "b")  # default: the checkout add runs in
    rows = b.events_of("add")
    assert rows[0][4] == sha and rows[0][9] == str(repo) and rows[1][9] == str(ROOT.resolve())
    assert b.sh("add", "--dir", str(tmp_path), "a", "HEAD", "1", "1", "out", "x").returncode == 2  # not a checkout
    run = Run(b)
    run.step()
    run.drain(finishing=True)
    assert {e[1]: e[2] for e in b.ev("C")} == {"a": str(repo), "b": str(ROOT.resolve())}


def test_old_seven_column_lines_still_parse(tmp_path):
    b = Batch(tmp_path)
    b.queue.write_text("j1\told\t@work\t2\t5\tout\ta\n#c\nj2\told\t@work\t2\t4\t-\tb\n")
    out = b.sh("list").stdout
    assert "j1" in out and "j2" in out
    run = Run(b)
    run.step()
    run.drain(finishing=True)
    assert {e[1]: e[2] for e in b.ev("C")} == {"a": str(ROOT.resolve()), "b": str(ROOT.resolve())}  # no column 8: the runner's checkout
    done = b.done()
    assert [d[8] for d in done] == ["0", "0"] and all(len(d) == 11 and d[7] == str(ROOT.resolve()) for d in done)


def test_the_real_clock_and_timer_path_still_drains_a_queue(tmp_path):
    """Everything above runs on the fake clock and tick handshake; this is the production path (wall clock, sleep between scans)
    with a job that ends at once, so only the outcome is asserted, never a duration."""
    b = Batch(tmp_path)
    b.add("a", 2, 1, "fail")
    r = b.sh("run", env={"SP2_BATCH_POLL": "0.05"})
    assert r.returncode == 0, r.stdout + r.stderr
    assert b.exit_codes() == {"j1": "7"} and b.ups() == ["up", "up --down"]
