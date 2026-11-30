"""tools/stages.py: a long job as stages with a log each, a status file, a heartbeat and a stall watchdog (no /dev/null, no && chain)."""

import importlib.util
import json
import os
import signal
import subprocess
import sys
import time
from pathlib import Path

import pytest

spec = importlib.util.spec_from_file_location("stages", Path(__file__).resolve().parent.parent / "tools" / "stages.py")
assert spec is not None and spec.loader is not None
stages = importlib.util.module_from_spec(spec)
sys.modules["stages"] = stages
spec.loader.exec_module(stages)
jobreg = sys.modules["jobreg"]  # (stages puts tools/ on the path and imports it)


@pytest.fixture(autouse=True)
def registry(tmp_path, monkeypatch):  # (never the machine's real /tmp/sp2-jobs: tests run in parallel and would refuse each other)
    monkeypatch.setattr(jobreg, "REG", tmp_path / "reg")
    monkeypatch.delenv("SP2_ALLOW_DUP", raising=False)
    # pytest itself may run under a runner (the lane's stages.py sets SP2_STAGED): then an in-process `exec` is os.execvp and
    # replaces pytest with the job, every later test dropped and the run exiting 0 (12-01: the full suite, 92 % in)
    monkeypatch.delenv("SP2_STAGED", raising=False)


def status(out):
    return json.loads((out / "status.json").read_text())


def test_every_stage_has_its_own_log_and_the_status_says_done(tmp_path):
    rc = stages.run("t", ["echo one", "echo two >&2"], tmp_path, tick=0.2)
    d = status(tmp_path)
    assert rc == 0 and d["state"] == "done" and [s["state"] for s in d["stages"]] == ["done", "done"]
    assert (tmp_path / d["stages"][0]["log"]).read_text() == "one\n" and (tmp_path / d["stages"][1]["log"]).read_text() == "two\n"
    assert d["commit"] and "dirty" in d


def test_a_failing_stage_stops_the_pipeline_and_leaves_the_rest_pending(tmp_path):
    rc = stages.run("t", ["echo a", "echo b; exit 3", "echo c"], tmp_path, tick=0.2)
    d = status(tmp_path)
    assert rc == 3 and d["state"] == "failed" and d["failed"] == 2
    assert [s["state"] for s in d["stages"]] == ["done", "failed", "pending"] and d["stages"][1]["rc"] == 3


def test_a_stage_with_no_output_and_no_cpu_is_killed_as_stalled(tmp_path):
    rc = stages.run("t", ["sleep 30"], tmp_path, tick=0.2, stall_min=0.03)  # 1.8 s
    d = status(tmp_path)
    assert rc == stages.STALLED_RC and d["state"] == "stalled" and d["stages"][0]["elapsed_s"] < 15


def test_a_silent_stage_that_burns_cpu_is_busy_not_stalled(tmp_path):
    busy = "python3 -c 'import time; t=time.time()\nwhile time.time()-t<4: pass'"
    rc = stages.run("t", [busy], tmp_path, tick=0.3, stall_min=0.03)
    assert rc == 0 and status(tmp_path)["state"] == "done"


def test_a_resume_from_a_stage_keeps_the_record_of_the_earlier_ones(tmp_path):
    stages.run("t", ["echo a", "exit 1"], tmp_path, tick=0.2)
    rc = stages.run("t", ["echo a", "echo fixed"], tmp_path, first=2, tick=0.2)
    d = status(tmp_path)
    assert rc == 0 and [s["state"] for s in d["stages"]] == ["done", "done"] and (tmp_path / d["stages"][0]["log"]).read_text() == "a\n"


def test_the_assets_pipeline_is_the_old_chain_stage_for_stage():
    """assets = build, servo, every space stage in order, delivery: one chain, the space stages written once (tools/stages.py SPACE)."""
    assert stages.PIPELINES["assets"] == ["npm run build", "npm run servo", *stages.PIPELINES["space"], "npm run delivery"]
    assert stages.PIPELINES["space"] and len(set(stages.PIPELINES["space"])) == len(stages.PIPELINES["space"])


def test_the_same_job_already_running_at_the_same_commit_is_refused_and_listed(tmp_path, capsys):
    jobreg.register("x", "echo hi", tmp_path, tmp_path, {"commit": stages.provenance()["commit"]})  # (this process stands for it)
    me = jobreg.REG / f"{os.getpid()}.json"
    rec = json.loads(me.read_text())
    rec["pid"] = os.getppid()  # a live pid that is not the runner's
    (jobreg.REG / f"{rec['pid']}.json").write_text(json.dumps(rec))
    me.unlink()
    assert stages.run("t", ["echo hi"], tmp_path / "o", tick=0.2, ident="echo hi") == stages.DUP_RC
    assert "REFUSED" in capsys.readouterr().err and not (tmp_path / "o" / "01-echo-hi.log").exists()
    assert stages.run("t", ["echo hi"], tmp_path / "o", tick=0.2, ident="echo hi", allow_dup=True) == 0
    assert jobreg.jobs_table() == 0 and "echo hi" in capsys.readouterr().out


def test_a_dead_runners_record_is_dropped_and_a_finished_job_leaves_none(tmp_path):
    jobreg.REG.mkdir()
    (jobreg.REG / "999999.json").write_text(json.dumps({"pid": 999999, "cmd": "x", "cwd": "/", "status": "/nope", "started": 0}))
    assert stages.run("t", ["echo a"], tmp_path, tick=0.2) == 0
    assert not list(jobreg.REG.glob("*.json"))


def test_a_stopped_tree_is_seen_as_paused_and_is_not_killed_as_stalled(tmp_path):
    p = subprocess.Popen(["sleep", "30"])
    try:
        os.kill(p.pid, signal.SIGSTOP)
        time.sleep(0.3)
        assert stages.tree_info(p.pid)[1] is True
    finally:
        p.kill()
        p.wait()
    assert stages.main(["exec", "--tick", "0.2", "--stall", "0.03", "--", "echo", "via exec"]) == 0


def test_the_job_s_output_reaches_the_caller_as_it_is_and_its_exit_code_too(tmp_path, capfd):
    rc = stages.run("t", ["echo hello; echo oops >&2; exit 7"], tmp_path, tick=0.2, ident="x")
    cap = capfd.readouterr()
    assert rc == 7 and cap.out == "hello\noops\n" and "failed rc=7" in cap.err  # (the heartbeat and summaries are stderr: stdout is the job's)
    assert (tmp_path / status(tmp_path)["stages"][0]["log"]).read_text() == "hello\noops\n"


def test_under_a_runner_exec_is_a_plain_exec_one_watcher_not_two(tmp_path):
    root = Path(__file__).resolve().parent.parent
    r = subprocess.run(["uv", "run", "--no-project", "python", str(root / "tools" / "stages.py"), "exec", "--", "echo", "hi there"],
                       capture_output=True, text=True, cwd=root,  # (uv warns on stderr that --frozen/--no-sync mean nothing with --no-project)
                       env={**{k: v for k, v in os.environ.items() if k not in ("UV_FROZEN", "UV_NO_SYNC")}, "SP2_STAGED": "1"})
    assert r.returncode == 0 and r.stdout == "hi there\n" and r.stderr == ""
