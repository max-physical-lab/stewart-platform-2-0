"""tools/rtf.sh: one RTF job at a time (the second waits and names the holder), the quiet wait
(a fake load) ends in a warning and still runs, the job sees SP2_LOCAL/SP2_WORKERS and the recorded
conditions, its exit status comes back; tools/lane.sh hints at rtf.sh for a timing command."""

import os
import subprocess
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
RTF = ROOT / "tools" / "rtf.sh"
LANE = ROOT / "tools" / "lane.sh"


def env(tmp: Path, **kw) -> dict:
    e = {k: v for k, v in os.environ.items() if not k.startswith(("SP2_RTF", "SP2_LANE"))}
    return e | {"SP2_RTF_LOCK": str(tmp / "rtf.lock"), "SP2_RTF_LOAD": "0.1", "SP2_RTF_PCORES": "4",
                "SP2_RTF_POLL": "0.1"} | kw


def rtf(tmp: Path, cmd: str, *flags: str, **kw) -> subprocess.Popen[str]:
    return subprocess.Popen(["sh", str(RTF), *flags, "sh", "-c", cmd], env=env(tmp, **kw),
                            stderr=subprocess.PIPE, text=True)


def stderr(p: subprocess.Popen[str]) -> str:
    assert p.stderr is not None
    return p.stderr.read()


def until(p: Path, timeout: float = 10) -> None:
    end = time.monotonic() + timeout
    while not p.exists():
        assert time.monotonic() < end, f"{p.name} never appeared"
        time.sleep(0.05)


def test_exclusive_second_job_waits_and_names_the_holder(tmp_path):
    go = tmp_path / "go"
    first = rtf(tmp_path, f"touch {tmp_path}/a; while [ ! -e {go} ]; do sleep 0.05; done")
    until(tmp_path / "a")
    second = rtf(tmp_path, f"touch {tmp_path}/b")
    time.sleep(1)
    assert not (tmp_path / "b").exists(), "two RTF jobs ran at once"
    go.touch()
    assert first.wait(10) == 0 and second.wait(10) == 0
    assert (tmp_path / "b").exists()
    err = stderr(second)
    assert "waiting for the RTF lock, held by:" in err and "touch" in err.split("held by:", 1)[1]


def test_job_environment_and_status(tmp_path):
    p = rtf(tmp_path, f'echo "$SP2_LOCAL $SP2_WORKERS $SP2_RTF_LOAD_BEFORE $SP2_RTF_TWIN" >{tmp_path}/e; exit 3')
    assert p.wait(10) == 3
    local, workers, load, twin = (tmp_path / "e").read_text().split()
    assert (local, workers, load) == ("1", "1", "0.1") and twin in ("paused", "busy", "down")
    err = stderr(p)
    assert "load before 0.1" in err and "after load" in err


def test_busy_machine_warns_after_the_quiet_wait_and_still_runs(tmp_path):
    p = rtf(tmp_path, f"touch {tmp_path}/ran", "--quiet-min", "0.02", SP2_RTF_LOAD="9")
    assert p.wait(15) == 0
    assert (tmp_path / "ran").exists()
    assert "WARNING machine not quiet" in stderr(p)


def test_lane_hints_at_rtf_for_a_timing_command(tmp_path):
    e = env(tmp_path) | {"SP2_LOCAL": "1", "SP2_LANE_DIR": str(tmp_path / "lane"),
                         "SP2_LANE_OLD": str(tmp_path / "old"), "SP2_LANE_LEGACY": str(tmp_path / "h"),
                         "SP2_LANE_SLOTS": "4", "SP2_LANE_GB": "0.5", "SP2_LANE_MAIN": "1"}
    timing = subprocess.run(["sh", str(LANE), "1", "echo", "space.bench"], env=e, capture_output=True, text=True)
    plain = subprocess.run(["sh", str(LANE), "1", "echo", "hello"], env=e, capture_output=True, text=True)
    assert "tools/rtf.sh" in timing.stderr and "tools/rtf.sh" not in plain.stderr
