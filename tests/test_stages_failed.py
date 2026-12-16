"""tools/stages.py and tools/jobrec.py (review round 1): an exception ends a pipeline run as `failed`, not `running` (else every resume relaunches
it); a record resumed MAX_RESUMES times that dies again is not relaunched. In process, with the state dir under a temp dir."""

import importlib.util
import signal
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent


def _load(name: str):
    """tools/<name>.py by file (tools/ is not a package; stages.py puts tools/ on the path for its own imports, as tests/test_stages.py does)."""
    spec = importlib.util.spec_from_file_location(name, ROOT / "tools" / f"{name}.py")
    assert spec is not None and spec.loader is not None
    mod = importlib.util.module_from_spec(spec)
    sys.modules[name] = mod
    spec.loader.exec_module(mod)
    return mod


stages = _load("stages")
jobrec = sys.modules["jobrec"]


def test_an_exception_in_a_pipeline_marks_its_record_failed(tmp_path, monkeypatch):
    monkeypatch.setenv("SP2_STATE_DIR", str(tmp_path / "state"))

    def boom(*_a, **_k):
        raise RuntimeError("boom")

    monkeypatch.setattr(stages, "run_stages", boom)
    with pytest.raises(RuntimeError):
        stages.run("probe", ["true"], tmp_path / "out", cwd=ROOT, record=True, record_id="probe-exc-1")
    assert jobrec.load("probe-exc-1")["state"] == "failed"


def test_a_record_that_has_died_max_resumes_times_is_not_relaunched(tmp_path, monkeypatch):
    monkeypatch.setenv("SP2_STATE_DIR", str(tmp_path / "state"))
    dead_pid = subprocess.Popen(["true"])  # a pid that no longer exists once it has exited
    dead_pid.wait()
    stages = [{"n": 1, "cmd": "true", "log": "1.log", "state": "running"}]
    rec = jobrec.start(
        "probe",
        jobrec.head_sha(ROOT),
        ROOT,
        tmp_path / "status.json",
        ["uv"],
        None,
        stages,
        1,
        rid="probe-cap-1",
        state="running",
        pid=dead_pid.pid,
    )
    rec["resumes"] = jobrec.MAX_RESUMES
    jobrec.save(rec)

    def no_relaunch(*_a, **_k):
        raise AssertionError("relaunched a record that already resumed MAX_RESUMES times")

    monkeypatch.setattr(jobrec, "spawn", no_relaunch)
    assert jobrec.resume({"probe": ["true"]}, dry=False) == 0
    assert jobrec.load("probe-cap-1")["state"] == "failed"


def test_the_chain_count_survives_the_relaunch_so_max_resumes_stops_a_resume_loop(tmp_path, monkeypatch):
    """The relaunched runner writes its own record (jobrec.start with the same id): the chain's count must come through that write, or every
    relaunch restarts at 1 and the cap never fires. The stub child runs the same jobrec.start call stages.run makes."""
    from types import SimpleNamespace

    monkeypatch.setenv("SP2_STATE_DIR", str(tmp_path / "state"))
    monkeypatch.setattr(jobrec, "boot_time", lambda: "boot-1")
    monkeypatch.setattr(jobrec, "head_sha", lambda _cwd: "sha-1")
    dead = subprocess.Popen(["true"])
    dead.wait()

    def stages_fresh():
        return [{"n": 1, "cmd": "true", "log": "1.log", "state": "pending"}]

    jobrec.start(
        "probe",
        "sha-1",
        tmp_path,
        tmp_path / "status.json",
        ["uv"],
        None,
        [{"n": 1, "cmd": "true", "log": "1.log", "state": "running"}],
        1,
        rid="chain-0",
        state="running",
        pid=dead.pid,
    )
    relaunched, booting = [], []

    def child(
        argv, _cwd, _name, _keep=None
    ):  # the relaunched `stages.py run` writes its record after its python starts: after the parent's own write
        rid, resume_of = argv[argv.index("--record-id") + 1], argv[argv.index("--resume-of") + 1]
        relaunched.append(rid)
        booting.append(
            lambda: jobrec.start(
                "probe",
                "sha-1",
                tmp_path,
                tmp_path / "status.json",
                ["uv"],
                None,
                stages_fresh(),
                1,
                rid=rid,
                resume_of=resume_of,
                state="running",
                pid=dead.pid,
            )
        )
        return SimpleNamespace(pid=dead.pid)

    monkeypatch.setattr(jobrec, "spawn", child)
    ids = iter(range(100))  # (two relaunches in one second from one process would share an id: make each unique)
    monkeypatch.setattr(jobrec, "make_id", lambda name, sha: f"{name}-{sha[:12]}-{next(ids)}")
    for _ in range(jobrec.MAX_RESUMES + 2):
        assert jobrec.resume({"probe": ["true"]}, dry=False) == 0
        while booting:
            booting.pop()()
    assert len(relaunched) == jobrec.MAX_RESUMES
    assert jobrec.load(relaunched[-1])["resumes"] == jobrec.MAX_RESUMES
    assert jobrec.load_all()[-1]["state"] == "failed"


def test_a_sigterm_stop_leaves_the_run_resumable_and_a_sigint_stop_does_not(tmp_path, monkeypatch):
    """A machine shutdown sends SIGTERM to user processes before SIGKILL: a run stopped that way must stay `running` (resume relaunches it), as a
    crash does. Ctrl-C (SIGINT) is the deliberate stop: `interrupted`, never relaunched. The stage signals its runner ($PPID) only once run_stage
    has installed its handlers (the ready file is written by the install itself): a signal before that would kill the test process."""
    monkeypatch.setenv("SP2_STATE_DIR", str(tmp_path / "state"))
    real_signal = signal.signal
    for sig, want in (("TERM", "running"), ("INT", "interrupted")):
        rid, ready = f"sig-{sig.lower()}", tmp_path / f"ready-{sig}"

        def installing(signum, handler, _ready=ready):
            old = real_signal(signum, handler)
            if signum == signal.SIGINT and callable(handler):  # run_stage installs TERM then INT
                _ready.touch()
            return old

        monkeypatch.setattr(stages.signal, "signal", installing)
        cmd = f"while [ ! -e {ready} ]; do sleep 0.05; done; kill -{sig} $PPID; sleep 30"
        stages.run("sigprobe", [cmd], tmp_path / rid, cwd=ROOT, record=True, record_id=rid)
        monkeypatch.setattr(stages.signal, "signal", real_signal)
        rec = jobrec.load(rid)
        assert rec["state"] == want, (sig, rec["state"], rec.get("note"))
