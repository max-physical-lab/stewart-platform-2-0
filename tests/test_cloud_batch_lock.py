"""tools/cloud-batch.sh run: one runner per queue (X23). Two runners against one stub queue run a queued job exactly once: the second
is refused and names the first's pid (with --follow it exits 0 saying so). A runner without --follow is refused with exit 1. A lock
left by a dead pid is taken over. batch_driver.py runs the scheduler on a fake clock; the second runner's refusal needs no ticks."""

import subprocess
import sys

from batch_driver import BATCH, ROOT, Batch, Run


def refuse(b: Batch, *args: str) -> subprocess.CompletedProcess:
    return subprocess.run(["bash", str(BATCH), "run", *args], env=b.env, cwd=ROOT, capture_output=True, text=True, timeout=120)


def lock_of(b: Batch):  # the runner lock (not the queue's own short lock: <queue>.lock, cloud-queue.sh)
    return b.queue.with_name(b.queue.name + ".runner")


def test_two_runners_on_one_queue_run_a_job_exactly_once(tmp_path):
    b = Batch(tmp_path)
    b.add("a", 4, 10, "a")  # a job that runs until its finish.a file says otherwise
    r1 = Run(b)  # the queue drains and the runner ends: a --follow one would wait on the fake clock
    r1.step()
    assert [s[0] for s in b.starts()] == ["j1"] and lock_of(b).is_dir()
    r2 = refuse(b, "--follow", "5")
    assert r2.returncode == 0 and f"already followed by pid {r1.p.pid}" in r2.stdout, (r2.returncode, r2.stdout, r2.stderr)
    assert [s[0] for s in b.starts()] == ["j1"]  # the queued job was not launched again
    r1.finish("a")
    out = r1.drain()
    assert "cloud-batch: summary" in out
    assert b.exit_codes() == {"j1": "0"} and [s[0] for s in b.starts()] == ["j1"]
    assert not lock_of(b).exists()  # the holder's lock went with its end


def test_a_second_runner_without_follow_is_refused_with_exit_1(tmp_path):
    b = Batch(tmp_path)
    b.add("a", 4, 10, "a")
    r1 = Run(b)  # the queue drains and the runner ends: a --follow one would wait on the fake clock
    r1.step()
    r2 = refuse(b)
    assert r2.returncode == 1 and f"already running as pid {r1.p.pid}" in r2.stderr, (r2.returncode, r2.stderr)
    assert [s[0] for s in b.starts()] == ["j1"]
    r1.finish("a")
    r1.drain()


def test_a_lock_left_by_a_dead_pid_is_taken_over(tmp_path):
    b = Batch(tmp_path)
    b.add("a", 4, 10, "a")
    dead = subprocess.Popen([sys.executable, "-c", "pass"])
    dead.wait()  # reaped: its pid is gone
    lock_of(b).mkdir()
    (lock_of(b) / "pid").write_text(f"{dead.pid}\n")
    r1 = Run(b)  # the queue drains and the runner ends: a --follow one would wait on the fake clock
    r1.step()
    assert [s[0] for s in b.starts()] == ["j1"]  # the runner was not refused: it took the stale lock over
    assert (lock_of(b) / "pid").read_text().strip() == str(r1.p.pid)  # and it is the new runner's now
    r1.finish("a")
    r1.drain()
