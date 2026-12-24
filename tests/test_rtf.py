"""tools/rtf.sh: one RTF job at a time (the second waits and names the holder), the quiet wait
(a fake load) ends in a warning and still runs, the job sees SP2_LOCAL/SP2_WORKERS and the recorded
conditions, its exit status comes back; tools/lane.sh hints at rtf.sh for a timing command."""

import subprocess
import time
from pathlib import Path
from tests.helpers import stderr
from tests.lane_harness import FAKE_JOBDESK, inherited_env, reap
from tests.waiting import holds_within, path_appears

ROOT = Path(__file__).resolve().parent.parent
RTF = ROOT / "tools" / "rtf.sh"
LANE = ROOT / "tools" / "lane.sh"


def env(tmp: Path, **kw) -> dict:
    e = inherited_env()
    return (
        e
        | {"SP2_RTF_LOCK": str(tmp / "rtf.lock"), "SP2_RTF_LOAD": "0.1", "SP2_RTF_PCORES": "4", "SP2_RTF_POLL": "0.1"}
        | kw
    )


def rtf(tmp: Path, cmd: str, *flags: str, **kw) -> subprocess.Popen[str]:
    return subprocess.Popen(
        ["sh", str(RTF), *flags, "sh", "-c", cmd], env=env(tmp, **kw), stderr=subprocess.PIPE, text=True
    )


def test_exclusive_second_job_waits_and_names_the_holder(tmp_path):
    go = tmp_path / "go"
    first = rtf(tmp_path, f"touch {tmp_path}/a; while [ ! -e {go} ]; do sleep 0.05; done")
    path_appears(tmp_path / "a")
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


def test_a_check_is_measured_at_once_and_only_a_red_one_waits_for_a_quiet_machine(tmp_path):
    """12-25: a ship waited 320 s for a quiet machine to run a 24 s check. Mutants: --gate that waits first; the first red run, or the second
    one's status, not looked at."""
    ran = tmp_path / "ran"
    count = f'echo "$SP2_RTF_LOAD_BEFORE" >>{ran}'
    p = rtf(tmp_path, count, "--gate", SP2_RTF_LOAD="9")
    assert p.wait(15) == 0 and ran.read_text() == "9\n"
    assert "not quiet" not in stderr(p), "a busy machine, and nobody waited"
    ran.unlink()
    p = rtf(tmp_path, f"{count}; [ $(wc -l <{ran}) = 2 ]", "--quiet-min", "0.02", "--gate", SP2_RTF_LOAD="9")
    assert p.wait(15) == 0 and ran.read_text() == "9\n9\n", "green when it ran again"
    first, _, again = stderr(p).partition("red at once")
    assert "not quiet" not in first and "WARNING machine not quiet" in again
    ran.unlink()
    p = rtf(tmp_path, f"{count}; exit $((2 + $(wc -l <{ran})))", "--gate")
    assert p.wait(15) == 4 and ran.read_text() == "0.1\n0.1\n", "red twice: the second run's status"


def _lane_stderr(tmp: Path, command: str) -> str:
    """tools/lane.sh's stderr for `echo <command>` until the hint line is out, or the run ends. The hint is printed before the lane
    admits the job, so the test does not wait for the job itself: on a host without lockf(1) (the hosted Linux runners) the admission
    never comes and the job would hold the test to its 600 s timer (46844361970 shard 8). The call's own lane (tmp) is reaped here."""
    tmp.mkdir(parents=True)
    e = env(tmp) | {
        "SP2_LOCAL": "1",
        "SP2_LANE_GB": "0.5",
        "SP2_LANE_MAIN": "1",
        "SP2_JOBDESK": str(FAKE_JOBDESK),
        "FAKE_JOBDESK": str(tmp),
    }
    err = tmp / "lane.err"
    with err.open("w") as f:
        p = subprocess.Popen(["sh", str(LANE), "1", "echo", command], env=e, stdout=subprocess.DEVNULL, stderr=f)
    try:
        holds_within(lambda: "tools/rtf.sh" in err.read_text() or p.poll() is not None, 60)
        return err.read_text()
    finally:
        p.kill()
        p.wait()
        reap(tmp)


def test_lane_hints_at_rtf_for_a_timing_command(tmp_path):
    timing = _lane_stderr(tmp_path / "timing", "space.bench")
    plain = _lane_stderr(tmp_path / "plain", "hello")
    assert "tools/rtf.sh" in timing
    assert "tools/rtf.sh" not in plain
