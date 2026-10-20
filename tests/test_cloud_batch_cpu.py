"""The box's CPU as the batch measures it (tools/cloud-batch-cpu.sh): busy cores over the last minute from the /proc/stat counters (status cpudc=, the KPI), none when the
newest reading is stale. CPU is no longer a capacity the admission asks for (r5-r7: held_idle 30 %, CPU busy 37-62 % with 70-80 jobs queued): tests/test_cloud_batch_wc.py.
The reading is a stand-in on the fake clock (tests/batch_driver.py Batch.cpu) here; the learned share of n (tools/cloud_cpu.py) and the real probe's command are below."""

import importlib.util
import subprocess
import sys

from batch_driver import ROOT, Batch, Run

_spec = importlib.util.spec_from_file_location("cloud_cpu", ROOT / "tools" / "cloud_cpu.py")
assert _spec and _spec.loader
sys.path.insert(0, str(ROOT / "tools"))
cc = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(cc)


def _status(b):
    return dict(kv.split("=") for kv in (b.run_dir() / "status").read_text().split())


def _warm(r, ticks=4, dt=15):  # readings 15 s apart
    for _ in range(ticks):
        r.step(dt)


def test_the_busy_cores_are_the_counters_growth_over_the_last_minute_and_none_when_stale(tmp_path):
    b = Batch(tmp_path)
    b.cpu(4)
    b.add("x", 2, 30, "a")
    r = Run(b)
    r.step()
    assert _status(b)["cpudc"] == "-1"  # one reading: no difference yet
    _warm(r, 2)  # readings at 0, 15, 30 s
    assert _status(b)["cpudc"] == "40"  # 4.0 of the 8 cores
    (b.state / "cpu.off").write_text("")  # the ssh to the box fails from now on
    r.step(35)  # t = 65: the newest reading is 35 s old (> 30 s)
    assert _status(b)["cpudc"] == "-1"
    (b.state / "cpu.off").unlink()
    b.cpu(2)
    _warm(r, 6)
    assert _status(b)["cpudc"] == "20"  # the window holds only the 2-core readings now
    r.finish("a")
    r.drain(dt=15)


def test_the_reading_is_one_ssh_to_the_box_the_state_file_names_and_no_aws(tmp_path):
    """tools/cloud-cpu.sh: the ip comes from $CLOUD_STATE/lane (no describe-instances), the box's /proc/stat counters, MemTotal/MemAvailable and loadavg come back as
    "<busy> <total> <MemTotal kB> <MemAvailable kB> <load x 100>"; no lane known = no reading (exit 1). A stand-in ssh first on the PATH: nothing leaves this machine."""
    bin_ = tmp_path / "bin"
    bin_.mkdir()
    (bin_ / "ssh").write_text(f'#!/bin/sh\necho "$@" > {tmp_path}/args\ncat > {tmp_path}/stdin\necho "123 456 65536 32768 250"\n')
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
    assert r.returncode == 0 and r.stdout.split() == ["123", "456", "65536", "32768", "250"], r
    args = (tmp_path / "args").read_text()
    script = (tmp_path / "stdin").read_text()  # the box's side goes in on stdin (tools/cloud-cpu-remote.sh)
    assert "ubuntu@203.0.113.9" in args and "sh -s" in args and "ControlMaster=auto" in args and not (tmp_path / "aws").exists(), args
    assert "/proc/stat" in script and "MemAvailable" in script and "/proc/loadavg" in script and "sp2-job-" in script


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
