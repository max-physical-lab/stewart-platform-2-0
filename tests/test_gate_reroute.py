"""tools/gate_reroute.py (X8): a cloud gate queued on the box past its threshold, with felix's room, is rerouted: its process is stopped,
the box's job is finished (the box stays up), and the reason is left for test-changed. Otherwise the gate is left alone.
The cloud gate is a real `sleep`; run.sh and the cancel command are stubs (SP2_RUN_SH, SP2_REROUTE_CANCEL)."""

import importlib.util
import os
import subprocess
import sys
from pathlib import Path

from tests.lane_harness import reaped  # noqa: F401 — autouse: the test's processes are torn down at its end

ROOT = Path(__file__).resolve().parent.parent
TOOL = ROOT / "tools" / "gate_reroute.py"
_spec = importlib.util.spec_from_file_location("gate_reroute", TOOL)
assert _spec and _spec.loader
G = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(G)

WAITING = "box: ok\nlane: waiting for 30 of 110 slots (10 × 1.28 GB; 14 free)\n"


def test_waiting_is_the_newest_lane_line_and_the_job_is_its_id():
    assert G.waiting(WAITING) and not G.waiting(WAITING + "lane: 10 of 24 slots (2 × 1 GB) after 6 s\n")
    assert G.job_id("box: x job work-fc6e5e27-94714 on 1.2.3.4\n") == "work-fc6e5e27-94714"
    assert G.job_id("nothing here") is None
    assert G.decide(601, True, 600) and not G.decide(599, True, 600) and not G.decide(601, False, 600)


def stub(tmp: Path, name: str, text: str) -> str:
    p = tmp / name
    p.write_text(f"#!/bin/sh\n{text}\n")
    p.chmod(0o755)
    return str(p)


def run_watch(tmp: Path, *, fits: bool, pid: int, after: str = "0.3") -> tuple[int, str]:
    dry = "echo 'place: felix — here: 30 of 24 slots; it fits there now'" if fits else "echo 'place: here — fits now'"
    run_sh = stub(tmp, "run.sh", dry)
    cancel = stub(tmp, "cancel.sh", f'echo "$1" > {tmp / "cancelled"}')
    log = tmp / "gate.log"
    log.write_text(WAITING + "box: job work-abc-1 detached\n")
    env = {"SP2_RUN_SH": f"sh {run_sh}", "SP2_REROUTE_CANCEL": f"sh {cancel}", "SP2_REROUTE_AFTER": after, "SP2_REROUTE_POLL": "0.05"}
    r = subprocess.run([sys.executable, str(TOOL), str(log), str(pid), "2", "tests/test_x.py"],
                       env={**os.environ, **env}, capture_output=True, text=True, timeout=60)
    return r.returncode, r.stderr


def test_a_queued_gate_moves_to_felix_when_felix_has_room(tmp_path):
    cloud = subprocess.Popen(["sleep", "60"])  # the gate's process: a real one, stopped by the reroute
    try:
        rc, err = run_watch(tmp_path, fits=True, pid=cloud.pid)
        assert rc == 0 and "rerouting the gate to felix" in err, err
        assert (tmp_path / "cancelled").read_text().strip() == "work-abc-1"  # the box's job finished, the box untouched
        assert Path(f"{tmp_path / 'gate.log'}.rerouted").exists()
        assert cloud.wait(timeout=10) != 0  # SIGTERM'd
    finally:
        cloud.kill()


def test_a_queued_gate_stays_when_felix_has_no_room(tmp_path):
    cloud = subprocess.Popen(["sleep", "1"])  # the gate ends on its own
    rc, err = run_watch(tmp_path, fits=False, pid=cloud.pid)
    assert rc == 0 and "rerouting" not in err
    assert not (tmp_path / "cancelled").exists() and not Path(f"{tmp_path / 'gate.log'}.rerouted").exists()
    cloud.wait(timeout=10)

