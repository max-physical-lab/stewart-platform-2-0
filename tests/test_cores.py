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


_PARENT = """
import multiprocessing as mp, os, sys, time
from concurrent.futures import ProcessPoolExecutor
from space.cores import die_with_parent

def spin(_):
    print(os.getpid(), flush=True)
    while True:
        pass

if __name__ == "__main__":
    ex = ProcessPoolExecutor(1, mp.get_context("spawn"), initializer=die_with_parent)
    ex.submit(spin, 0)
    time.sleep(60)
"""


def test_a_pool_worker_dies_with_its_parent(tmp_path):
    """space/cores.py die_with_parent: a SIGKILLed parent's busy worker exits within seconds."""
    import os
    import select
    import signal
    import subprocess
    import sys
    import time
    from pathlib import Path

    import psutil

    def alive(pid: int) -> bool:
        try:
            return psutil.Process(pid).status() != psutil.STATUS_ZOMBIE
        except psutil.NoSuchProcess:
            return False

    (tmp_path / "parent.py").write_text(_PARENT)
    env = {**os.environ, "PYTHONPATH": str(Path(__file__).parents[1])}
    proc = subprocess.Popen([sys.executable, str(tmp_path / "parent.py")], stdout=subprocess.PIPE, text=True, env=env)
    child = None
    try:
        assert proc.stdout is not None
        assert select.select([proc.stdout], [], [], 60)[0], "the worker never started"
        child = int(proc.stdout.readline())  # the worker is spinning
        proc.send_signal(signal.SIGKILL)
        proc.wait(10)
        t0 = time.time()
        while alive(child) and time.time() - t0 < 10:
            time.sleep(0.2)
        assert not alive(child), "the worker outlived its parent"
    finally:
        proc.kill()
        if child is not None and alive(child):
            os.kill(child, signal.SIGKILL)
