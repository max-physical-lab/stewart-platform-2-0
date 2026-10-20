"""No `cloud-batch.sh run` outlives the test that started it. Five of them once polled for hours as orphans (ppid 1): a test that failed
(or was interrupted) halfway never wrote the go.N file its scheduler waits for. Two guards: tests/conftest.py kills any scheduler a test
left alive (batch_driver.reap: the whole process group) and fails a test that passed while leaving one; and the scheduler ends by itself when
the test process that drives it is gone (SP2_BATCH_WATCH_PID), for the cases where no teardown runs at all (a SIGKILL, a crashed xdist worker)."""

import os
import signal
import subprocess

from batch_driver import Batch, Run, reap


def _alive(pid: int) -> bool:
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    return True


def test_reap_kills_the_scheduler_and_the_jobs_it_started(tmp_path):
    b = Batch(tmp_path)
    b.add("a", 2, 5, "a")
    r = Run(b)
    r.step()
    job = int(b.ev("P")[0][2])  # the stub job's pid
    assert r.alive() and _alive(job)
    assert reap() == [r.p.pid]
    assert not r.alive() and not _alive(r.p.pid)
    r.until(lambda: not _alive(job), "the job to be gone")
    assert reap() == []  # nothing left to kill the second time


def test_a_scheduler_whose_test_is_gone_ends_by_itself(tmp_path):
    """The driving process is a stand-in that dies without any teardown: the scheduler notices at its next wait and exits (143), jobs killed."""
    b = Batch(tmp_path)
    b.add("a", 2, 5, "a")
    stand_in = subprocess.Popen(["sleep", "600"])
    r = Run(b, env={"SP2_BATCH_WATCH_PID": str(stand_in.pid)})
    r.step()
    job = int(b.ev("P")[0][2])
    stand_in.send_signal(signal.SIGKILL)
    stand_in.wait()
    r.until(lambda: not r.alive(), "the orphaned scheduler to end")
    assert r.p.returncode == 143
    r.until(lambda: not _alive(job), "the job to be gone")
