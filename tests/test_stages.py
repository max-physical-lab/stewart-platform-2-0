"""tools/stages.py: a long job as stages with a log each, a status file, a heartbeat and a stall watchdog (no /dev/null, no && chain)."""

import errno
import importlib.util
import json
import os
import shlex
import signal
import subprocess
import sys
import time
from pathlib import Path

import pytest

SELECTED_BY = ("tests/test_g474c_*.py",)

spec = importlib.util.spec_from_file_location("stages", Path(__file__).resolve().parent.parent / "tools" / "stages.py")
assert spec is not None and spec.loader is not None
stages = importlib.util.module_from_spec(spec)
sys.modules["stages"] = stages
spec.loader.exec_module(stages)
jobreg = sys.modules["jobreg"]  # (stages puts tools/ on the path and imports it)
from core.proc import group_alive
from tests.waiting import wait_until

TOOLS = Path(__file__).resolve().parent.parent / "tools"


@pytest.fixture(autouse=True)
def registry(
    tmp_path, monkeypatch
):  # (never the machine's real /tmp/sp2-jobs: tests run in parallel and would refuse each other)
    monkeypatch.setattr(jobreg, "REG", tmp_path / "reg")
    monkeypatch.delenv("SP2_ALLOW_DUP", raising=False)
    # pytest itself may run under a runner (the lane's stages.py sets SP2_STAGED): then an in-process `exec` is os.execvp and
    # replaces pytest with the job, every later test dropped and the run exiting 0 (12-01: the full suite, 92 % in)
    monkeypatch.delenv("SP2_STAGED", raising=False)
    monkeypatch.setattr(
        stages, "OUT", tmp_path / "stages-out"
    )  # (reap_orphans scans OUT: never the machine's real pipelines' records)


def status(out):
    return json.loads((out / "status.json").read_text())


def test_the_firmware_pipeline_runs_every_g474_test_file():
    """`npm run fw:test` is every tests/test_g474c_*.py, a file added later included (#1877)."""
    root = TOOLS.parent
    words = [w for c in stages.PIPELINES["fw-test"] for w in shlex.split(c)]
    ran = {p for w in words if w.startswith("tests/") for p in root.glob(w)}
    assert ran and ran == set(root.glob("tests/test_g474c_*.py"))


def test_every_stage_has_its_own_log_and_the_status_says_done(tmp_path):
    rc = stages.run("t", ["echo one", "echo two >&2"], tmp_path, tick=0.2)
    d = status(tmp_path)
    assert rc == 0 and d["state"] == "done" and [s["state"] for s in d["stages"]] == ["done", "done"]
    assert (tmp_path / d["stages"][0]["log"]).read_text() == "one\n" and (
        tmp_path / d["stages"][1]["log"]
    ).read_text() == "two\n"
    assert d["commit"] and "dirty" in d


def test_a_failing_stage_stops_the_pipeline_and_leaves_the_rest_pending(tmp_path):
    rc = stages.run("t", ["echo a", "echo b; exit 3", "echo c"], tmp_path, tick=0.2)
    d = status(tmp_path)
    assert rc == 3 and d["state"] == "failed" and d["failed"] == 2
    assert [s["state"] for s in d["stages"]] == ["done", "failed", "pending"] and d["stages"][1]["rc"] == 3


def test_a_stage_with_no_output_and_no_cpu_is_killed_as_stalled(tmp_path):
    rc = stages.run("t", ["sleep 30"], tmp_path, tick=0.2, stall_min=0.03)  # 1.8 s
    d = status(tmp_path)
    assert rc == stages.STALLED_RC and d["state"] == "stalled"
    assert not group_alive(d["stages"][0]["pgid"])  # the stall killed the stage's group: its 30 s sleep did not run out


def test_a_wall_clock_jump_does_not_kill_a_healthy_quiet_stage(tmp_path, monkeypatch):
    """A laptop sleep/wake steps the wall clock forward by hours; the watchdog measures silence on the monotonic clock, so it does not fire."""
    real = time.time
    started = (
        tmp_path / "started"
    )  # (the job writes it once it runs; the step lands 0.6 s later, after its start-up CPU has been counted)

    def jumping():
        return real() + (3600.0 if started.exists() and real() - started.stat().st_mtime > 0.6 else 0.0)

    monkeypatch.setattr(time, "time", jumping)
    rc = stages.run(
        "t", [f"touch {started}; sleep 2.5"], tmp_path / "out", tick=0.2, stall_min=0.5
    )  # 30 s stall bound, a 2.5 s job
    assert rc == 0 and status(tmp_path / "out")["state"] == "done"


def test_a_silent_stage_that_burns_cpu_is_busy_not_stalled(tmp_path):
    busy = "python3 -c 'import time; t=time.time()\nwhile time.time()-t<4: pass'"
    rc = stages.run("t", [busy], tmp_path, tick=0.3, stall_min=0.03)
    assert rc == 0 and status(tmp_path)["state"] == "done"


def test_a_resume_from_a_stage_keeps_the_record_of_the_earlier_ones(tmp_path):
    stages.run("t", ["echo a", "exit 1"], tmp_path, tick=0.2)
    rc = stages.run("t", ["echo a", "echo fixed"], tmp_path, first=2, tick=0.2)
    d = status(tmp_path)
    assert (
        rc == 0
        and [s["state"] for s in d["stages"]] == ["done", "done"]
        and (tmp_path / d["stages"][0]["log"]).read_text() == "a\n"
    )


def test_the_assets_pipeline_is_the_old_chain_stage_for_stage():
    """assets = build, display, servo, every space stage in order, delivery: one chain, the space stages written once (tools/stages.py SPACE)."""
    assert stages.PIPELINES["assets"] == [
        "npm run build",
        "npm run display",
        "npm run servo",
        *stages.PIPELINES["space"],
        "npm run delivery",
    ]
    assert stages.PIPELINES["space"] and len(set(stages.PIPELINES["space"])) == len(stages.PIPELINES["space"])


def running(tree, out: Path) -> None:
    """`echo hi` already running on `tree`: this process's record under a live pid that is not the runner's."""
    prov = sys.modules["stage_status"].provenance(tree)
    jobreg.register("x", "echo hi", out, tree, prov)
    me = jobreg.REG / f"{os.getpid()}.json"
    rec = json.loads(me.read_text())
    rec["pid"] = os.getppid()
    (jobreg.REG / f"{rec['pid']}.json").write_text(json.dumps(rec))
    me.unlink()


def test_the_same_command_from_another_tree_is_not_the_same_job(tmp_path):
    """#887: the commit was read where stages.py sits (lane.sh takes the main checkout's), so two trees looked alike and one was refused."""
    trees = []
    for name in ("a", "b"):
        tree = tmp_path / name
        tree.mkdir()
        (tree / "f").write_text(name)
        for args in (
            ["init", "-q"],
            ["add", "f"],
            ["-c", "user.name=t", "-c", "user.email=t@t", "commit", "-qm", name],
        ):
            subprocess.run(["git", "-C", str(tree), *args], check=True)
        trees.append(tree)
    a, b = trees
    running(a, tmp_path)
    assert stages.run("t", ["echo hi"], tmp_path / "ob", tick=0.2, ident="echo hi", cwd=b) == 0
    assert stages.run("t", ["echo hi"], tmp_path / "oa", tick=0.2, ident="echo hi", cwd=a) == stages.DUP_RC


def test_the_same_job_already_running_at_the_same_commit_is_refused_and_listed(tmp_path, capsys):
    running(stages.ROOT, tmp_path)
    assert stages.run("t", ["echo hi"], tmp_path / "o", tick=0.2, ident="echo hi") == stages.DUP_RC
    assert "REFUSED" in capsys.readouterr().err and not (tmp_path / "o" / "01-echo-hi.log").exists()
    assert stages.run("t", ["echo hi"], tmp_path / "o", tick=0.2, ident="echo hi", allow_dup=True) == 0
    assert jobreg.jobs_table() == 0 and "echo hi" in capsys.readouterr().out


def test_a_dead_runners_record_is_dropped_and_a_finished_job_leaves_none(tmp_path):
    jobreg.REG.mkdir()
    (jobreg.REG / "999999.json").write_text(
        json.dumps({"pid": 999999, "cmd": "x", "cwd": "/", "status": "/nope", "started": 0})
    )
    assert stages.run("t", ["echo a"], tmp_path, tick=0.2) == 0
    assert not list(jobreg.REG.glob("*.json"))


def test_a_stopped_tree_is_seen_as_paused_and_is_not_killed_as_stalled(tmp_path):
    p = subprocess.Popen(["sleep", "30"])
    try:
        os.kill(p.pid, signal.SIGSTOP)
        wait_until(lambda: stages.tree_info(p.pid)[1] is True, 10, "the stopped tree seen as paused")
    finally:
        p.kill()
        p.wait()
    assert stages.main(["exec", "--tick", "0.2", "--stall", "0.03", "--", "echo", "via exec"]) == 0


def test_the_job_s_output_reaches_the_caller_as_it_is_and_its_exit_code_too(tmp_path, capfd):
    rc = stages.run("t", ["echo hello; echo oops >&2; exit 7"], tmp_path, tick=0.2, ident="x")
    cap = capfd.readouterr()
    assert (
        rc == 7 and cap.out == "hello\n" and "oops\n" in cap.err and "failed rc=7" in cap.err
    )  # stdout is the job's, its stderr stays stderr
    log = (
        tmp_path / status(tmp_path)["stages"][0]["log"]
    ).read_text()  # the log has both streams (their order between them is the pumps')
    assert sorted(log.splitlines()) == ["hello", "oops"]


def test_a_caller_that_merges_stdout_and_stderr_sees_the_jobs_own_order(tmp_path):
    """Our fd 1 and fd 2 are one pipe (the caller ran 2>&1): the job's two streams share it, so its write order is exact."""
    n = 300
    cmd = f'i=1; while [ $i -le {n} ]; do echo "out $i"; echo "err $i" >&2; i=$((i+1)); done'
    child = (
        "import importlib.util, sys\n"
        "from pathlib import Path\n"
        f"spec = importlib.util.spec_from_file_location('stages', {str(TOOLS / 'stages.py')!r})\n"
        "m = importlib.util.module_from_spec(spec)\n"
        "sys.modules['stages'] = m\n"
        "spec.loader.exec_module(m)\n"
        f"out = Path({str(tmp_path)!r})\n"
        f"st = m.Status('t', [{cmd!r}], out)\n"
        "sys.exit(m.run_stage(st, st.data['stages'][0], out, 30, 1800))\n"
    )
    r = subprocess.run(
        [sys.executable, "-c", child], stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, timeout=120
    )
    assert r.returncode == 0
    assert r.stdout.splitlines() == [f"{k} {i}" for i in range(1, n + 1) for k in ("out", "err")]


def test_a_log_that_cannot_be_written_does_not_block_the_job_and_fails_the_stage(tmp_path, monkeypatch, capfd):
    real_open = open

    class FullDisk:  # a log whose every write fails with ENOSPC; close and flush behave
        def __init__(self, fh):
            self._fh = fh

        def write(self, _chunk):
            raise OSError(errno.ENOSPC, "No space left on device")

        def flush(self):
            self._fh.flush()

        def close(self):
            self._fh.close()

        def __enter__(self):
            return self

        def __exit__(self, *exc):
            self.close()

    monkeypatch.setattr(stages, "open", lambda path, mode: FullDisk(real_open(path, mode)), raising=False)
    marker = tmp_path / "done.marker"
    line = "padding " * 10
    cmd = f'i=0; while [ $i -lt 3000 ]; do echo "line $i {line}"; i=$((i+1)); done; touch {marker}'  # (> 64 KB: a blocked job stops here)
    rc = stages.run(
        "t", [cmd], tmp_path, tick=0.2, stall_min=0.03, ident="x"
    )  # (a blocked job is killed as stalled, rc 124)
    d = status(tmp_path)
    assert marker.exists() and rc == stages.LOG_RC and rc != stages.STALLED_RC
    assert (
        d["state"] == "failed"
        and d["stages"][0]["state"] == "failed"
        and "No space left" in d["stages"][0]["log_error"]
    )
    assert capfd.readouterr().out.count("line ") == 3000  # the caller still gets every line


def test_under_a_runner_exec_is_a_plain_exec_one_watcher_not_two(tmp_path):
    root = Path(__file__).resolve().parent.parent
    r = subprocess.run(
        [
            sys.executable,
            str(root / "tools" / "stages.py"),
            "exec",
            "--",
            "echo",
            "hi there",
        ],  # (the project's python: stages.py imports hwc.ops, as lane.sh runs it)
        capture_output=True,
        text=True,
        cwd=root,
        env={**{k: v for k, v in os.environ.items() if k not in ("UV_FROZEN", "UV_NO_SYNC")}, "SP2_STAGED": "1"},
    )
    assert r.returncode == 0 and r.stdout == "hi there\n" and r.stderr == ""


def test_a_finished_stage_leaves_no_process_of_its_group_behind(tmp_path):
    assert stages.run("t", ["sleep 60 & echo $!"], tmp_path, tick=0.2) == 0
    d = status(tmp_path)
    assert not group_alive(
        d["stages"][0]["pgid"]
    )  # (the background sleep was in the stage's group: the runner's finally killed it)


def test_a_sigkilled_runner_leaves_its_stage_group_and_the_next_run_reaps_it(tmp_path, monkeypatch):
    monkeypatch.setattr(stages, "OUT", tmp_path)  # (reap looks under OUT: the records of this test live there)
    out = tmp_path / "o"
    code = (
        f"import sys, pathlib; sys.path.insert(0, {str(TOOLS)!r}); import stages, jobreg\n"
        f"jobreg.REG = pathlib.Path({str(tmp_path / 'reg-runner')!r})\n"
        f"stages.run('t', ['sleep 60 & sleep 60'], pathlib.Path({str(out)!r}), tick=0.2)\n"
    )
    runner = subprocess.Popen([sys.executable, "-c", code])
    try:
        end = time.monotonic() + 20
        while True:  # the stage's group is recorded while it runs
            d = status(out) if (out / "status.json").exists() else {"stages": [{}]}
            if d["stages"][0].get("pgid") and d["stages"][0].get("state") == "running":
                break
            assert time.monotonic() < end, "the runner never recorded its stage"
            time.sleep(0.05)
        pgid = d["stages"][0]["pgid"]
        runner.kill()
    finally:
        runner.wait()  # (reaped: a zombie runner would still look alive to reap_orphans)
    assert group_alive(pgid)  # the stage outlived its runner
    assert stages.run("t", ["echo next"], tmp_path / "o2", tick=0.2) == 0
    assert not group_alive(pgid)
    assert status(out)["stages"][0]["state"] == "reaped" and status(out)["state"] == "interrupted"


def test_a_group_whose_leader_is_not_the_recorded_process_is_left_alone(tmp_path, monkeypatch):
    monkeypatch.setattr(stages, "OUT", tmp_path)
    out = tmp_path / "o"
    out.mkdir()
    sleeper = subprocess.Popen(["sleep", "30"], start_new_session=True)
    try:
        (out / "status.json").write_text(
            json.dumps(
                {
                    "name": "t",
                    "pid": 999999,
                    "state": "running",
                    "stages": [
                        {
                            "n": 1,
                            "cmd": "sleep 30",
                            "state": "running",
                            "pgid": sleeper.pid,
                            "leader_started": "a start time that is not this one",
                        }
                    ],
                }
            )
        )
        assert stages.run("t", ["echo ok"], tmp_path / "o2", tick=0.2) == 0
        assert (
            group_alive(sleeper.pid) and status(out)["stages"][0]["state"] == "running"
        )  # (a reused pid is not ours to kill)
    finally:
        sleeper.kill()
        sleeper.wait()


_CHILD_HEAD = (
    "import importlib.util, json, sys\n"
    "from pathlib import Path\n"
    f"spec = importlib.util.spec_from_file_location('stages', {str(TOOLS / 'stages.py')!r})\n"
    "m = importlib.util.module_from_spec(spec)\n"
    "sys.modules['stages'] = m\n"
    "spec.loader.exec_module(m)\n"
)


def test_a_job_whose_stderr_was_closed_at_start_writes_each_line_to_its_log_once(tmp_path):
    """Finding 4: the log is opened on an fd of 3 or more, so a closed fd 2 cannot become the log (each chunk would be written twice)."""
    cmd = "echo out1; echo err1 >&2; echo out2; echo err2 >&2"
    child = (
        _CHILD_HEAD
        + f"out = Path({str(tmp_path)!r})\nst = m.Status('t', [{cmd!r}], out)\nsys.exit(m.run_stage(st, st.data['stages'][0], out, 30, 1800))\n"
    )
    r = subprocess.run(
        [sys.executable, "-c", child],
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        timeout=60,
        preexec_fn=lambda: os.close(2),
    )
    assert r.returncode == 0, r.stdout + r.stderr
    log = (tmp_path / status(tmp_path)["stages"][0]["log"]).read_text()
    assert sorted(log.splitlines()) == ["err1", "err2", "out1", "out2"], log


def test_a_pipe_held_by_a_detached_process_fails_the_stage_and_the_log_says_it_is_incomplete(tmp_path):
    """Finding 5: a setsid'd child keeps the job's stdout after the group is dead; its late output is not in the log, and the stage says so."""
    late = shlex.join([sys.executable, "-c", "import os, time; os.setsid(); time.sleep(3); print('late', flush=True)"])
    cmd = f"{late} & sleep 1; echo first"  # (the child is detached (setsid) before the job's group is killed at the job's end)
    child = (
        _CHILD_HEAD + f"m.PUMP_JOIN_S = 0.5\n"
        f"out = Path({str(tmp_path)!r})\n"
        f"st = m.Status('t', [{cmd!r}], out)\n"
        "rc = m.run_stage(st, st.data['stages'][0], out, 30, 1800)\n"
        "Path(out, 'result.json').write_text(json.dumps({'rc': rc, 'log_error': st.data['stages'][0].get('log_error')}))\n"
    )
    r = subprocess.run(
        [sys.executable, "-c", child], stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, timeout=60
    )
    assert r.returncode == 0, r.stdout + r.stderr
    result = json.loads((tmp_path / "result.json").read_text())
    assert result["rc"] == stages.LOG_RC, result
    assert "output pipe still held open by a detached process" in result["log_error"], result
    log = (tmp_path / status(tmp_path)["stages"][0]["log"]).read_text()
    assert log == "first\n", log  # nothing claimed complete: the late line never reaches the log


def test_a_stage_a_unit_test_runs_is_not_backfilled_into_the_history(tmp_path, monkeypatch):
    """#320: a stage run under a test (PYTEST_CURRENT_TEST) writes no record, and its status file says so: the backfill, run later outside any
    test, must not turn it into one (the stage records of tests/test_lane.py reached the real ledger that way)."""
    hist = sys.modules["estimate_history"]  # (stages imports the module by its bare name)
    monkeypatch.setenv("SP2_ESTIMATE_DIR", str(tmp_path / "est"))
    monkeypatch.setattr(hist, "root", lambda: tmp_path)  # the backfill reads design/out/stages/jobs under this root
    out = tmp_path / "design" / "out" / "stages" / "jobs" / "j1"
    assert stages.run("t", ["echo a"], out, tick=0.2) == 0  # (pytest sets PYTEST_CURRENT_TEST while this test runs)
    monkeypatch.delenv("PYTEST_CURRENT_TEST")
    assert hist.backfill() == 0
    assert not (tmp_path / "est" / "runs").exists() or not any((tmp_path / "est" / "runs").glob("*.json"))


def _est(median):
    from types import SimpleNamespace

    return SimpleNamespace(median=median)


def _printing_run(tmp_path, monkeypatch, cmds, estimate_of, rcs):
    """run_stages with the stage runner stubbed; `estimate_of(cmd)` is the history lookup the printing decisions read."""
    out = tmp_path / "out"
    out.mkdir(exist_ok=True)
    st = stages.Status("t", cmds, out)

    def fake_run_stage(_st, s, _out, _tick, _stall, _cwd=None):
        s["state"] = "running"
        return rcs[s["cmd"]]

    monkeypatch.setattr(stages, "run_stage", fake_run_stage)
    monkeypatch.setattr(stages.estimate, "estimate", estimate_of)
    monkeypatch.setattr(stages.estimate, "line", lambda cmd: f"est {cmd}")
    monkeypatch.setattr(stages.estimate, "pipeline_line", lambda name, cs: "PIPE")
    monkeypatch.setattr(stages.estimate_history, "record_stage", lambda *a: None)
    monkeypatch.setattr(stages.jobrec, "progress", lambda *a, **k: None)
    return stages.run_stages(st, cmds, out, 1, 0.2, 30.0)


def test_a_quick_successful_pipeline_prints_nothing(tmp_path, monkeypatch, capsys):
    """§9: success is the result: a quick successful pipeline prints no estimate line and no completion line."""
    rc = _printing_run(tmp_path, monkeypatch, ["echo a", "echo b"], lambda cmd: None, {"echo a": 0, "echo b": 0})
    assert rc == 0 and capsys.readouterr().err == ""


def test_a_broken_estimate_prints_nothing_and_fails_nothing(tmp_path, monkeypatch, capsys):
    """The estimate is advisory (printing only): a broken lookup reads as no history, never as a failed stage."""

    def boom(cmd):
        raise RuntimeError("no history")

    rc = _printing_run(tmp_path, monkeypatch, ["echo a"], boom, {"echo a": 0})
    assert rc == 0 and capsys.readouterr().err == ""


def test_a_long_expected_stage_prints_its_estimate_but_no_completion_for_a_quick_success(tmp_path, monkeypatch, capsys):
    rc = _printing_run(tmp_path, monkeypatch, ["longcmd"], lambda cmd: _est(120.0), {"longcmd": 0})
    err = capsys.readouterr().err
    assert rc == 0 and "[t] 1/1 est longcmd" in err and "PIPE" not in err and "rc=0" not in err, err


def test_a_pipeline_total_over_a_minute_prints_and_exactly_a_minute_does_not(tmp_path, monkeypatch, capsys):
    medians = {"a": 30.0, "b": 30.0}
    rc = _printing_run(tmp_path, monkeypatch, ["a", "b"], lambda cmd: _est(medians[cmd]), {"a": 0, "b": 0})
    assert rc == 0 and capsys.readouterr().err == ""  # (exactly a minute is not long)
    medians["a"] = 31.0  # (31+30: the total prints, neither stage is long enough for its own line)
    rc = _printing_run(tmp_path, monkeypatch, ["a", "b"], lambda cmd: _est(medians[cmd]), {"a": 0, "b": 0})
    err = capsys.readouterr().err
    assert rc == 0 and "[t] PIPE" in err and "est a" not in err and "rc=0" not in err, err


def test_a_failed_stage_keeps_its_completion_context_and_stops_the_pipeline(tmp_path, monkeypatch, capsys):
    rc = _printing_run(tmp_path, monkeypatch, ["bad", "never"], lambda cmd: None, {"bad": 3, "never": 0})
    err = capsys.readouterr().err
    assert rc == 3 and "[t] 1/2 bad: failed rc=3" in err and "2/2" not in err, err


def test_the_stage_root_follows_sp2_stages_dir(tmp_path, monkeypatch):
    """#320: a stage's jobs and status go under SP2_STAGES_DIR when it is set (tests/test_lane.py points it at its tmp dir)."""
    monkeypatch.setenv("SP2_STAGES_DIR", str(tmp_path / "stages"))
    spec = importlib.util.spec_from_file_location(
        "stages_env", Path(__file__).resolve().parent.parent / "tools" / "stages.py"
    )
    assert spec is not None and spec.loader is not None
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    assert mod.OUT == tmp_path / "stages"
