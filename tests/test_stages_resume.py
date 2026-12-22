"""tools/jobrec.py + `stages.py resume` / `jobs`: a pipeline run killed mid-stage is relaunched from that stage, finished stages are kept,
a moved checkout is not resumed. Every run here is a real subprocess of a throwaway checkout (a git repo holding tools/ and core/, with a
fake pipeline added to its PIPELINES), so a SIGKILL is a real one and the relaunch runs the checkout's own stages.py."""

import json
import os
import shutil
import subprocess
import sys
import time
from pathlib import Path

import pytest

from core.proc import leader_start

ROOT = Path(__file__).resolve().parent.parent
GIT = ["git", "-c", "user.name=t", "-c", "user.email=t@t"]
WAIT_TICKS = (
    600  # the fake stage 2 gives up after 600 x 0.1 s (60 s): a stage left waiting exits by itself, never for hours
)


@pytest.fixture(autouse=True)
def _no_stage_left_waiting(tmp_path):
    """A test that ends (or fails) before it releases its stage 2 leaves a waiting loop: release it, then assert none is left for this
    test's GO file (a loop of this test's own tmp dir: the only processes it may kill)."""
    go = tmp_path / "GO"
    yield
    go.touch()
    end = time.monotonic() + 10
    while (left := _waiting_on(go)) and time.monotonic() < end:
        time.sleep(0.1)
    for pid in left:  # (a loop that did not exit on GO: killed here, and reported)
        os.kill(pid, 9)
    assert not left, f"stage loop(s) left waiting on {go}: pids {left}"


def _waiting_on(go: Path) -> list[int]:
    out = subprocess.run(["ps", "-axo", "pid=,command="], capture_output=True, text=True).stdout.splitlines()
    return [int(line.split(None, 1)[0]) for line in out if f"[ -e {go} ]" in line]


def _checkout(tmp: Path, cmds: list[str]) -> Path:
    ck = tmp / "ck"
    # all of tools/, not a list of the files stages.py needs today: a list went stale when stages.py began importing estimate (6ccb7b0e)
    # and every run died on that import, so no stage ever started
    shutil.copytree(ROOT / "tools", ck / "tools", ignore=shutil.ignore_patterns("__pycache__"))
    shutil.copytree(ROOT / "core", ck / "core", ignore=shutil.ignore_patterns("__pycache__"))
    shutil.copytree(
        ROOT / "estimates", ck / "estimates", ignore=shutil.ignore_patterns("__pycache__")
    )  # (stages.py imports estimates.estimate_history since the library move (#1749): without it every run dies on that import, as with estimate before)
    reg = ck / "tools" / "jobreg.py"  # (the machine's /tmp/sp2-jobs is not the test's)
    reg.write_text(reg.read_text().replace('REG = Path("/tmp/sp2-jobs")', f"REG = Path({str(tmp / 'reg')!r})"))
    st = ck / "tools" / "stages.py"  # the fake pipeline joins the real PIPELINES of this checkout's copy
    st.write_text(st.read_text().replace("PIPELINES = {", f"PIPELINES = {{\n    'fake': {cmds!r},", 1))
    subprocess.run([*GIT, "init", "-q"], cwd=ck, check=True)
    subprocess.run([*GIT, "add", "-A"], cwd=ck, check=True)
    subprocess.run([*GIT, "commit", "-qm", "init"], cwd=ck, check=True)
    return ck


def _env(state: Path, **extra: str) -> dict:
    drop = (
        "SP2_STAGED",
        "SP2_LANE_REQUEST",
        "SP2_LANE_GRANT",
        "SP2_LANE_HELD",
        "SP2_WORKERS",
        "SP2_ALLOW_DUP",
        "UV_PROJECT_ENVIRONMENT",
        "UV_FROZEN",
        "UV_NO_SYNC",
    )  # (the three the record carries: tools/jobrec.py; felix-run's job sets them)
    return {**{k: v for k, v in os.environ.items() if k not in drop}, "SP2_STATE_DIR": str(state), **extra}


def _records(state: Path, name: str = "fake") -> list[dict]:
    d = state / "jobs"
    recs = [json.loads(f.read_text()) for f in sorted(d.glob("*.json"))] if d.is_dir() else []
    return sorted([r for r in recs if r["name"] == name], key=lambda r: r["started"])


def _wait(pred, what: str, timeout: float = 60.0):
    end = time.monotonic() + timeout
    while not pred():
        assert time.monotonic() < end, f"timed out: {what}"
        time.sleep(0.1)


def _killed_in_stage_2(tmp: Path, **env: str):
    """A runner SIGKILLed while its stage 2 waits for GO: the stage's group outlives it (as after a power cut, nothing else runs).
    Returns (checkout, state dir, the record of the killed run's id)."""
    ran, go = tmp / "ran", tmp / "GO"
    ran.mkdir()
    wait = f"i=0; until [ -e {go} ]; do i=$((i+1)); [ $i -lt {WAIT_TICKS} ] || exit 3; sleep 0.1; done"
    cmds = [
        f"echo x >> {ran}/1",
        f"{wait}; echo x >> {ran}/2",
        f'echo x >> {ran}/3; printf %s "${{UV_PROJECT_ENVIRONMENT:-none}}" > {ran}/venv',
    ]
    ck, state = _checkout(tmp, cmds), tmp / "state"
    runner = subprocess.Popen(
        [sys.executable, "tools/stages.py", "run", "fake"],
        cwd=ck,
        env=_env(state, **env),
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )
    status = ck / "design" / "out" / "stages" / "fake" / "status.json"

    def in_stage_2():
        return (
            status.exists()
            and json.loads(status.read_text())["stages"][1].get("pid") is not None
            and json.loads(status.read_text())["stages"][1]["state"] == "running"
        )

    try:
        _wait(in_stage_2, "stage 2 running")
    finally:
        runner.kill()
        runner.wait()
    (rec,) = _records(state)
    assert rec["state"] == "running" and rec["current"] == 2 and rec["stages"][0]["state"] == "done"
    return ck, state, rec, go, ran


def _resume(ck: Path, state: Path, *flags: str) -> subprocess.CompletedProcess:
    return subprocess.run(
        [sys.executable, "tools/stages.py", "resume", *flags],
        cwd=ck,
        env=_env(state),
        capture_output=True,
        text=True,
        timeout=120,
    )


def _finished_resume(state: Path, old_id: str) -> dict:
    _wait(
        lambda: any(r["resume_of"] == old_id and r["state"] in ("done", "failed") for r in _records(state)),
        "the resumed run ends",
        180,
    )
    return next(r for r in _records(state) if r["resume_of"] == old_id)


def test_a_killed_run_is_resumed_from_its_stage_and_its_finished_stages_are_kept(tmp_path):
    ck, state, old, go, ran = _killed_in_stage_2(tmp_path)
    dry = _resume(ck, state, "--dry")
    assert dry.returncode == 0 and "would resume from stage 2/3" in dry.stderr
    assert _records(state)[0]["state"] == "running"  # a dry run changes nothing

    go.touch()  # (the orphaned stage 2 may now finish; the resumed run does it again: the stage is rerun from its start)
    assert _resume(ck, state).returncode == 0
    new = _finished_resume(state, old["id"])
    assert new["state"] == "done" and new["from"] == 2 and new["pid"] != old["pid"]
    assert [s["state"] for s in new["stages"]] == ["done", "done", "done"]
    assert (ran / "1").read_text() == "x\n"  # stage 1 finished before the kill: not run again
    assert (ran / "3").read_text() == "x\n"
    assert _records(state)[0]["state"] == "resumed" and _records(state)[0]["resumed_by"] == new["id"]

    out = subprocess.run(
        [sys.executable, "tools/stages.py", "jobs", "--json"], cwd=ck, env=_env(state), capture_output=True, text=True
    )
    rows = json.loads(out.stdout)
    assert [r["state"] for r in rows if r["name"] == "fake"] == ["resumed", "done"]


def test_a_resumed_run_keeps_the_project_python_the_run_had(tmp_path):
    """#464: a felix-run worktree has no .venv; its job got the keyed venv through UV_PROJECT_ENVIRONMENT, which the launchd job that resumes
    after a reboot does not have. The record carries it and the relaunch (and a run resumed from that one) gets it back."""
    venv = str(tmp_path / "keyed-venv")
    ck, state, old, go, ran = _killed_in_stage_2(tmp_path, UV_PROJECT_ENVIRONMENT=venv)
    assert old["env"] == {"UV_PROJECT_ENVIRONMENT": venv} and not (ck / ".venv").exists()
    go.touch()
    assert _resume(ck, state).returncode == 0  # (_env drops UV_PROJECT_ENVIRONMENT: the resuming job has none)
    new = _finished_resume(state, old["id"])
    assert new["state"] == "done" and new["env"] == {"UV_PROJECT_ENVIRONMENT": venv}
    assert (ran / "venv").read_text() == venv


def test_a_runner_whose_pid_is_alive_but_whose_boot_changed_is_resumed(tmp_path):
    """A reboot: the pid can be reused by another process, the boot time is what says the runner is gone."""
    ck, state, old, go, _ran = _killed_in_stage_2(tmp_path)
    ppid = os.getppid()  # a live process that is not the runner
    path = state / "jobs" / f"{old['id']}.json"
    old.update(pid=ppid, pid_started=leader_start(ppid), boot="0")  # the record's boot is not this boot
    path.write_text(json.dumps(old))
    go.touch()
    assert _resume(ck, state).returncode == 0
    assert _finished_resume(state, old["id"])["state"] == "done"


def test_a_checkout_moved_to_another_sha_is_not_resumed(tmp_path):
    ck, state, old, go, ran = _killed_in_stage_2(tmp_path)
    subprocess.run([*GIT, "commit", "-q", "--allow-empty", "-m", "moved on"], cwd=ck, check=True)
    assert _resume(ck, state).returncode == 0
    (stale,) = [r for r in _records(state) if r["id"] == old["id"]]
    assert stale["state"] == "interrupted" and stale["note"].startswith("stale: checkout at ")
    assert not [r for r in _records(state) if r["resume_of"] == old["id"]]  # nothing was relaunched
    go.touch()
    assert not (ran / "2").exists() and not (ran / "3").exists()


def test_only_pipelines_of_the_checkout_are_resumed(tmp_path):
    """Opt-in: a record whose name is not in PIPELINES is listed as not resumed, and nothing is relaunched for it."""
    ck, state, old, _go, _ran = _killed_in_stage_2(tmp_path)
    old.update(name="unlisted")
    (state / "jobs" / f"{old['id']}.json").write_text(json.dumps(old))
    assert _resume(ck, state).returncode == 0
    assert _records(state, "unlisted")[0]["state"] == "running"
