"""The batch keeps the box's CPUs full on what the box MEASURES, not only on the n the jobs declare (r5: 13.1 of 32 cores on average with 83 jobs queued and
every slot taken). Next to the slot rule, a job that does not fit by slots may start on top of them when the box's busy cores of the last minute leave room for
what the job is expected to burn (the share of its n that earlier runs of that kind burned, default 0.8), memory fits, charged slots stay within 2 x SLOTS, no
test gate is on its way and a minute has passed since the last start. The reading is the box's /proc/stat counters (tools/cloud-cpu.sh; here a stand-in on the
fake clock, tests/batch_driver.py Batch.cpu); no reading or a stale one = the slot rule alone. 8 vCPU box = 10 slots, cap 20 charged."""

import importlib.util
import json
import subprocess
import sys

from batch_driver import ROOT, Batch, Run

_spec = importlib.util.spec_from_file_location("cloud_cpu", ROOT / "tools" / "cloud_cpu.py")
assert _spec and _spec.loader
sys.path.insert(0, str(ROOT / "tools"))
cc = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(cc)


def _two(b, n_a=8, n_b=4, cores=1.0, a_opts=(), b_opts=(), env=None):
    """A (n_a) holds the box's slots; B (n_b) does not fit beside it (8 + 4 > 10) and waits for the measured CPU."""
    b.cpu(cores)
    b.add("x", n_a, 30, "a", "out", *a_opts)
    b.add("x", n_b, 30, "b", "out", *b_opts)
    return Run(b, env=env)


def _started(b):
    return [s[2] for s in b.starts()]


def _meta(b):
    return dict(kv.split("=") for kv in (b.run_dir() / "meta").read_text().split())


def _status(b):
    return dict(kv.split("=") for kv in (b.run_dir() / "status").read_text().split())


def _warm(r, ticks=4, dt=15):  # readings 15 s apart: past the minimum span, A's start (t0) still inside the hysteresis
    for _ in range(ticks):
        r.step(dt)


def test_a_job_that_does_not_fit_by_slots_starts_on_the_measured_idle_cpu_after_the_gap(tmp_path):
    b = Batch(tmp_path)
    r = _two(b)
    r.step()
    assert _started(b) == ["a"]  # B: 8 + 4 > 10 slots, and no reading yet
    _warm(r, 3)  # t = 45 s: the box shows 1 of 8 cores busy, but A started 45 s ago, the reading has not necessarily seen it
    assert _started(b) == ["a"]
    r.step(15)  # t = 60 s
    assert _started(b) == ["a", "b"]
    st = _status(b)
    assert st["over"] == "1" and st["busy"] == "12" and 0 <= int(st["cpudc"]) <= 15, st  # 12 charged of 10 slots; ~1 core measured
    r.finish("a", "b")
    out = r.drain(dt=15)
    assert "j2 started over the slots" in out and "box burns 1.0 of 8 cores" in out, out
    assert _meta(b)["over_starts"] == "1"
    k = json.loads((tmp_path / "out" / "kpi.jsonl").read_text().splitlines()[-1])
    assert k["over_starts"] == 1 and 10 <= k["meas_busy_pct"] <= 15, k  # 1 of 8 cores


def test_nothing_starts_over_the_slots_when_the_box_has_no_room_for_it(tmp_path):
    """The box burns 7 of 8 cores: B is expected to burn 4 x 0.8 = 3.2 cores more. The slot rule alone, as before."""
    b = Batch(tmp_path)
    r = _two(b, cores=7)
    r.step()
    _warm(r, 8)  # 2 minutes
    assert _started(b) == ["a"] and _status(b)["over"] == "0"
    b.cpu(3)  # it frees up (the stand-in reads the file at the next reading); a minute later the window shows it
    r.step(15)
    _warm(r, 5)
    assert _started(b) == ["a", "b"]
    r.finish("a", "b")
    r.drain(dt=15)


def test_the_headroom_is_tunable(tmp_path):
    """7.6 busy + 3.2 expected = 10.8 > 8 cores; with a headroom of 3 cores (SP2_BATCH_CPU_HEADROOM) the job is let in; at 0 it is not."""
    for headroom, expected in (("0", ["a"]), ("3", ["a", "b"])):
        sub = tmp_path / f"h{headroom}"
        sub.mkdir()
        b = Batch(sub)
        b.cpu(7.6)
        b.add("x", 8, 30, "a")
        b.add("x", 4, 30, "b")
        r = Run(b, env={"SP2_BATCH_CPU_HEADROOM": headroom})
        r.step()
        _warm(r, 6)
        assert _started(b) == expected, headroom
        r.finish(*expected)
        r.drain(dt=15, finishing=True)


def test_a_stale_or_missing_reading_leaves_the_slot_rule_alone(tmp_path):
    b = Batch(tmp_path)
    r = _two(b)
    r.step()
    _warm(r, 2)  # readings at 0, 15, 30 s
    (b.state / "cpu.off").write_text("")  # the ssh to the box fails from now on
    r.step(35)  # t = 65 s: the newest reading is 35 s old (> 30 s), the gap since A's start is over
    assert _started(b) == ["a"] and _status(b)["cpudc"] == "-1"
    _warm(r, 4)
    assert _started(b) == ["a"]
    (b.state / "cpu.off").unlink()  # readings again: two of them span 15 s, the window is fresh
    r.step(15)
    r.step(15)
    r.step(15)
    assert _started(b) == ["a", "b"]
    r.finish("a", "b")
    r.drain(dt=15, finishing=True)


def test_no_reading_stand_in_means_no_oversubscription_at_all(tmp_path):
    b = Batch(tmp_path)  # SP2_BATCH_CPU=true: a command that prints nothing
    b.add("x", 8, 30, "a")
    b.add("x", 4, 30, "b")
    r = Run(b)
    r.step()
    _warm(r, 8)
    assert _started(b) == ["a"] and _status(b)["cpudc"] == "-1"
    r.finish("a")
    r.step(15)
    assert _started(b) == ["a", "b"]  # by slots, once A is gone
    r.finish("b")
    r.drain(dt=15)


def test_memory_that_does_not_fit_refuses_the_job_though_the_cpu_is_idle(tmp_path):
    b = Batch(tmp_path)
    (tmp_path / "state" / "mem").write_text("20\n")  # 17.1 GB of lane share
    r = _two(b, a_opts=("--mem", "1"), b_opts=("--mem", "4"))  # 8 x 1 + 4 x 4 = 24 GB
    r.step()
    _warm(r, 8)
    assert _started(b) == ["a"] and _status(b)["over"] == "0"
    r.finish("a")
    r.step(15)
    assert _started(b) == ["a", "b"]  # alone, the memory fits
    r.finish("b")
    r.drain(dt=15)


def test_a_test_gate_on_its_way_stops_the_oversubscription_even_after_the_hold_limit(tmp_path):
    """tools/cloud-run.sh --lane-prio 0 leaves $CLOUD_STATE/gate.<pid>. For SP2_GATE_HOLD_S the batch starts nothing; after that it goes on by slots, but a gate that
    is still about needs the CPU: nothing is added on top of the slots until it is gone."""
    b = Batch(tmp_path)
    sleeper = subprocess.Popen(["sleep", "600"])
    try:
        (tmp_path / "state" / f"gate.{sleeper.pid}").write_text("1000000\n")
        r = _two(b, env={"SP2_GATE_HOLD_S": "30"})
        r.step()
        assert _started(b) == []  # the hold
        r.step(31)
        r.step(15)
        assert _started(b) == ["a"]  # past the 30 s hold: by slots
        _warm(r, 8)
        assert _started(b) == ["a"] and _status(b)["gates"] == "1"
        sleeper.kill()
        sleeper.wait()
        r.step(15)
        r.step(15)
        assert _started(b) == ["a", "b"]
        r.finish("a", "b")
        r.drain(dt=15, finishing=True)
    finally:
        sleeper.kill()


def test_charged_slots_never_pass_twice_the_slots(tmp_path):
    """Cap 20 charged. A (8) + B (8) = 16 is let in over the 10 slots; C (8) would be 24: refused though the CPU is idle, until a job ends."""
    b = Batch(tmp_path)
    b.cpu(1)
    for name in "abc":
        b.add("x", 8, 30, name)
    r = Run(b)
    r.step()
    _warm(r, 10)  # 2.5 minutes
    assert _started(b) == ["a", "b"] and _status(b)["busy"] == "16" and _status(b)["over"] == "1"
    r.finish("a")
    r.step(15)  # busy 8: C fits by slots? 8 + 8 = 16 > 10: over (16 <= 20), after the gap since B
    _warm(r, 4)
    assert _started(b) == ["a", "b", "c"] and _status(b)["over"] == "2"
    r.finish("b", "c")
    r.drain(dt=15)


def test_a_minute_must_pass_between_starts_so_the_reading_can_see_the_last_one(tmp_path):
    b = Batch(tmp_path)
    b.cpu(1)
    b.add("x", 8, 30, "a")
    b.add("x", 4, 30, "b")
    b.add("x", 3, 20, "c")  # (8 + 3 > 10: not by slots)
    r = Run(b)
    r.step()
    _warm(r, 4)  # t = 60: B is let in over the slots
    assert _started(b) == ["a", "b"]
    r.step(15)
    r.step(15)
    r.step(15)  # t = 105: C would fit the cap (14 <= 20) and the cores, but B is only 45 s old
    assert _started(b) == ["a", "b"]
    r.step(15)  # t = 120
    assert _started(b) == ["a", "b", "c"]
    r.finish("a", "b", "c")
    r.drain(dt=15)


def test_oversubscription_can_be_switched_off(tmp_path):
    b = Batch(tmp_path)
    r = _two(b, env={"SP2_BATCH_OVER": "0"})
    r.step()
    _warm(r, 8)
    assert _started(b) == ["a"]
    r.finish("a")
    r.drain(dt=15, finishing=True)


def test_the_learned_share_of_n_lets_a_job_in_that_the_default_would_keep_out(tmp_path):
    """A kind of job that burned 0.3 of its n (cpu_s 60 over 100 s on 2 processes, the box's `@@SP2 cpu_s=` line) is expected to burn 4 x 0.3 = 1.2 cores:
    6.5 busy + 1.2 <= 8. Unmeasured it would be 4 x 0.8 = 3.2 and 6.5 + 3.2 > 8."""
    for learned in (False, True):
        sub = tmp_path / f"l{int(learned)}"
        sub.mkdir()
        b = Batch(sub)
        (b.state / "finish.tests").mkdir()
        (b.state / "peak.tests").mkdir()
        if learned:
            (b.state / "peak.tests" / "test_p.py").write_text("@@SP2 cpu_s=60.0 wall_s=100 p=2\n")
        b.cpu(6.5)
        b.add("x", 8, 30, "blk")
        b.add("x", 2, 5, "tests/test_p.py")  # 8 + 2 = 10: fits by slots, ends first and teaches
        b.add("x", 4, 30, "tests/test_p.py")
        assert b.sh("hold", "j3").returncode == 0
        r = Run(b)
        r.step()
        r.finish("tests/test_p.py")
        r.step(15)
        assert (sub / "cpu-learned.tsv").exists() == learned
        assert b.sh("release", "j3").returncode == 0
        _warm(r, 7)
        assert ("tests/test_p.py" in _started(b)[2:]) == learned, (learned, b.starts())
        assert len(b.ev("S")) == (3 if learned else 2)
        r.finish("blk")
        r.drain(dt=15, finishing=True)


def test_the_reading_is_one_ssh_to_the_box_the_state_file_names_and_no_aws(tmp_path):
    """tools/cloud-cpu.sh: the ip comes from $CLOUD_STATE/lane (no describe-instances), the box's /proc/stat counters come back as "<busy> <total>"; no lane known = no
    reading (exit 1). A stand-in ssh first on the PATH: nothing leaves this machine."""
    bin_ = tmp_path / "bin"
    bin_.mkdir()
    (bin_ / "ssh").write_text(f'#!/bin/sh\necho "$@" > {tmp_path}/args\necho "123 456 65536 32768"\n')
    (bin_ / "aws").write_text(f'#!/bin/sh\necho aws >> {tmp_path}/aws\nexit 1\n')
    for f in bin_.iterdir():
        f.chmod(0o755)
    state = tmp_path / "state"
    state.mkdir()
    env = {"PATH": f"{bin_}:/usr/bin:/bin", "SP2_CLOUD_STATE": str(state), "HOME": str(tmp_path)}
    r = subprocess.run(["bash", str(ROOT / "tools" / "cloud-cpu.sh")], env=env, capture_output=True, text=True, timeout=30)
    assert r.returncode == 1 and not (tmp_path / "args").exists()  # (no lane in the state file)
    (state / "lane").write_text("i-abc 203.0.113.9\n")
    r = subprocess.run(["bash", str(ROOT / "tools" / "cloud-cpu.sh")], env=env, capture_output=True, text=True, timeout=30)
    assert r.returncode == 0 and r.stdout.split() == ["123", "456", "65536", "32768"], r
    args = (tmp_path / "args").read_text()
    assert "ubuntu@203.0.113.9" in args and "/proc/stat" in args and "MemAvailable" in args and "ControlMaster=auto" in args and not (tmp_path / "aws").exists(), args


def test_cloud_cpu_learns_the_share_like_the_memory(tmp_path, monkeypatch):
    monkeypatch.setattr(cc, "LEARNED", tmp_path / "cpu.tsv")
    run = "@@SP2 cpu_s={} wall_s={} p={}\n"
    assert cc.describe("pytest tests/test_a.py") == (0.8, "default")  # nothing measured: the default
    assert cc.learn("pytest tests/test_a.py", run.format("150.0", 100, 30)) == 0.05
    assert cc.learn("pytest tests/test_a.py", "no line here\n") is None and cc.learn("echo hi", run.format("5.0", 10, 1)) is None  # (no key: no kind of job)
    assert cc.describe("uv run pytest tests/test_a.py -n 4") == (0.05, "measured")
    for cpu in ("2400", "4000", "3000", "3000", "3000", "3000"):  # more cores than its share (threads) is capped at 1; KEEP = 5 runs
        cc.learn("pytest tests/test_a.py", run.format(cpu, 100, 30))
    assert cc.learn("npm run assets", run.format("100.0", 100, 4)) == 0.25
    share, kind = cc.describe("pytest tests/test_a.py")
    assert kind == "measured" and share == 1.0 and [ln for ln in (tmp_path / "cpu.tsv").read_text().splitlines() if ln.startswith("tests/")][0].count("\t") == 1 + 5  # key, kind, five values
    # a mix of keys: its own `set` once it has run, else the largest `exact` among its keys
    both = "npm run assets && pytest tests/test_a.py"
    assert cc.describe(both) == (1.0, "measured")
    cc.learn(both, run.format("200.0", 100, 4))
    assert cc.describe(both) == (0.5, "measured") and cc.describe("npm run assets") == (0.25, "measured")  # the mix says nothing about one part
    out = subprocess.run([sys.executable, str(ROOT / "tools" / "cloud_cpu.py"), "est-many"], input=f"{both}\nnpm run assets\necho x\n", text=True, capture_output=True,
                         env={"SP2_CPU_LEARNED": str(tmp_path / "cpu.tsv"), "PATH": "/usr/bin:/bin"})
    assert out.stdout.splitlines() == ["500\tmeasured", "250\tmeasured", "800\tdefault"], out
