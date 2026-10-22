"""tools/cloud-state.sh gate_mem_learn / gate_mem_gb: a test gate's memory a process is what gates measured, not the default
(four gates once declared 180 GB of a 62 GB box while their peaks were 2.4-10 GB, and the batch kept the opportunistic jobs out)."""

import os
import subprocess
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def _sh(state: Path, script: str, *args: str) -> subprocess.CompletedProcess:
    return subprocess.run(["bash", "-c", f'. "{ROOT}/tools/cloud-state.sh"; {script}', "_", *args], capture_output=True, text=True,
                          env={**os.environ, "SP2_CLOUD_STATE": str(state)})


def test_the_median_of_the_learned_gates_and_none_before_three(tmp_path):
    state = tmp_path / "state"
    state.mkdir()
    for i, (g, p) in enumerate([(9.97, 13), (5.68, 14), (35.56, 16)]):
        log = tmp_path / f"g{i}.log"
        log.write_text(f"PASSED\n@@SP2 cpu_s=1 wall_s=2 p={p}\n@@SP2 peak_gb={g} p={p}\n@@SP2 times boot=1\n")
        assert _sh(state, 'gate_mem_learn "$1"', str(log)).returncode == 0
        if i == 1:
            assert _sh(state, "gate_mem_gb").returncode == 1  # two gates: not enough to go by
    r = _sh(state, "gate_mem_gb")
    assert r.returncode == 0 and r.stdout.strip() == "0.77", r.stdout  # 0.41, 0.77, 2.22: the median, not the heavy one


def test_a_gate_log_without_a_peak_teaches_nothing(tmp_path):
    state = tmp_path / "state"
    state.mkdir()
    log = tmp_path / "x.log"
    log.write_text("no marker\n")
    assert _sh(state, 'gate_mem_learn "$1"', str(log)).returncode == 0 and not (state / "gate-mem").exists()
