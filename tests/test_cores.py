"""space/cores.py: a parallel job's process count, the idle cores up to SP2_WORKERS (else 2)."""

import os
import subprocess
import sys
from pathlib import Path

import pytest

from core import procpool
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
import os, time
from core.procpool import pool

def spin(_):
    print(os.getpid(), flush=True)
    while True:
        pass

if __name__ == "__main__":
    ex = pool(2)
    for i in range(2):
        ex.submit(spin, i)
    time.sleep(5)  # the workers are spinning by now: exit with them busy, no cleanup
    os._exit(0)
"""


def test_a_pool_worker_dies_with_its_parent(tmp_path):
    """core/procpool.py pool: the parent's os._exit (no cleanup, no SIGKILL) leaves no busy worker running within seconds."""
    import os
    import select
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
    workers: list[int] = []
    try:
        assert proc.stdout is not None
        while len(workers) < 2:  # each spinning task reports its worker's pid
            assert select.select([proc.stdout], [], [], 60)[0], "the workers never started"
            workers.append(int(proc.stdout.readline()))
        proc.wait(30)  # the parent's os._exit
        t0 = time.time()
        while any(alive(w) for w in workers) and time.time() - t0 < 5:
            time.sleep(0.2)
        assert not any(alive(w) for w in workers), f"workers outlived their parent: {[w for w in workers if alive(w)]}"
    finally:
        proc.kill()
        for w in workers:
            if alive(w):
                os.kill(w, 9)


def test_the_pool_is_spawn_and_runs_its_initializer_after_die_with_parent(monkeypatch):
    calls = []
    monkeypatch.setattr(procpool, "die_with_parent", lambda: calls.append("die"))
    procpool._chained(lambda *a: calls.append(a), (1, 2))
    assert calls == ["die", (1, 2)]  # the parent watch comes first, whatever the caller's initializer does
    made = {}
    monkeypatch.setattr(procpool, "ProcessPoolExecutor", lambda n, **kw: made.update(n=n, **kw))
    procpool.pool(3, initializer=print, initargs=("x",))
    assert (
        made["n"] == 3 and made["mp_context"].get_start_method() == "spawn" and made["initargs"][:2] == (print, ("x",))
    )


_SHARE = """
from core import procpool


def bring_numba():  # a caller's initializer: its module has numba imported before the worker's share is set
    import numba  # noqa: F401


def kernel_threads():
    import numba

    @numba.njit(parallel=True)
    def ids(n):
        for i in numba.prange(n):
            pass
        return numba.get_num_threads()

    return ids(64), numba.config.NUMBA_NUM_THREADS


if __name__ == "__main__":
    with procpool.pool(2, initializer=bring_numba) as ex:
        print(*ex.submit(kernel_threads).result())
"""


def test_a_pools_workers_share_the_jobs_cores(tmp_path):
    """12-13: a job granted p cores told each of its p workers p threads."""
    script = tmp_path / "share.py"
    script.write_text(_SHARE)
    env = {**os.environ, "NUMBA_NUM_THREADS": "4", "PYTHONPATH": str(Path(__file__).resolve().parents[1])}
    r = subprocess.run([sys.executable, str(script)], env=env, capture_output=True, text=True, timeout=300)
    assert r.returncode == 0 and r.stdout.split() == ["2", "2"], (r.stdout, r.stderr[-2000:])


def test_a_jobs_grant_bounds_its_processes_and_walk_threads(monkeypatch):
    from space import walkbatch  # lazy: the collision side

    monkeypatch.delenv("SP2_WORKERS", raising=False)
    monkeypatch.delenv("SP2_WALK_THREADS", raising=False)
    monkeypatch.setenv("NUMBA_NUM_THREADS", "1")
    assert procpool.size(8) == 1 and walkbatch.threads() == 1
    monkeypatch.setenv("SP2_WALK_THREADS", "4")
    assert walkbatch.threads() == 1
