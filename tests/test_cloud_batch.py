"""tools/cloud-batch.sh against stub cloud-run.sh / cloud-up.sh: LPT order, the slot cap, one --down at the
end, a stalled job killed, the summary and the done file. No AWS; a job's command is its stub script."""

import os
import re
import subprocess
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
BATCH = ROOT / "tools" / "cloud-batch.sh"

STUB_RUN = r"""#!/bin/bash
# args: -w n ref cmd [paths...]; cmd = "<seconds>" or "stall" or "fail"
n=$2; cmd=$4
echo "S $n $cmd $(date +%s.%N 2>/dev/null || date +%s)" >> "$STUB_EVENTS"
echo "C $cmd $(pwd -P)" >> "$STUB_EVENTS"
case $cmd in
  stall) echo "one line"; sleep 60 ;;
  fail) sleep 0.2; echo "E $n $cmd" >> "$STUB_EVENTS"; exit 7 ;;
  *) echo "working"; sleep "$cmd" ;;
esac
echo "E $n $cmd" >> "$STUB_EVENTS"
"""
STUB_UP = '#!/bin/bash\necho "up${1:+ $*}" >> "$STUB_EVENTS"\n'


class Batch:
    def __init__(self, tmp: Path):
        self.tmp = tmp
        (tmp / "run.sh").write_text(STUB_RUN)
        (tmp / "up.sh").write_text(STUB_UP)
        (tmp / "state").mkdir()
        (tmp / "state" / "vcpu").write_text("8\n")  # 8 vCPU -> 10 slots
        self.events = tmp / "events"
        self.queue = tmp / "q.tsv"
        self.env = {
            **os.environ,
            "SP2_BATCH_QUEUE": str(self.queue),
            "SP2_BATCH_RUN": str(tmp / "run.sh"),
            "SP2_BATCH_UP": str(tmp / "up.sh"),
            "SP2_BATCH_SAR": 'echo "sar stub" > "$1"',
            "SP2_BATCH_POLL": "0.1",
            "SP2_CLOUD_STATE": str(tmp / "state"),
            "STUB_EVENTS": str(self.events),
        }

    def sh(self, *args, **kw):
        env = {**self.env, **kw.pop("env", {})}
        return subprocess.run(["bash", str(BATCH), *args], env=env, capture_output=True, text=True, cwd=ROOT, **kw)

    def add(self, owner, n, est, cmd, paths="out"):
        r = self.sh("add", owner, "HEAD", str(n), str(est), paths, cmd)
        assert r.returncode == 0, r.stderr
        return r.stdout

    def lines(self):
        return self.events.read_text().splitlines() if self.events.exists() else []

    def summary(self):
        out = ROOT / "design" / "out" / "cloud"
        return max(out.glob("batch-*.md"), key=lambda p: p.stat().st_mtime)

    def run_dir(self):  # the newest batch dir (a running batch has one before its summary exists)
        return max((ROOT / "design" / "out" / "cloud").glob("batch-*/"), key=lambda p: p.name)


def test_add_resolves_ref_and_list_reports(tmp_path):
    b = Batch(tmp_path)
    b.add("a", 4, 10, "1")
    b.add("b", 8, 30, "1")
    sha = subprocess.run(["git", "rev-parse", "HEAD"], capture_output=True, text=True, cwd=ROOT).stdout.strip()
    rows = [ln.split("\t") for ln in b.queue.read_text().splitlines()]
    assert [r[0] for r in rows] == ["j1", "j2"] and rows[0][2] == sha
    out = b.sh("list").stdout
    assert out.index("j2") < out.index("j1")  # longest first
    assert "total 280 vCPU·min" in out and "10 slots" in out


def test_run_refuses_an_empty_queue(tmp_path):
    b = Batch(tmp_path)
    r = b.sh("run")
    assert r.returncode == 1 and "empty" in r.stderr and not b.lines()


def test_lpt_order_slot_cap_down_once_and_summary(tmp_path):
    b = Batch(tmp_path)
    # 10 slots. LPT: 6 (est 40), 6 (est 30) can't both run -> the 4 (est 20) fills the gap, then the rest.
    b.add("a", 4, 5, "0.4")
    b.add("b", 6, 40, "1.2")
    b.add("c", 6, 30, "0.8")
    b.add("d", 4, 20, "fail")
    r = b.sh("run", timeout=120)
    assert r.returncode == 0, r.stdout + r.stderr
    ev = [ln.split() for ln in b.lines()]
    starts = [e for e in ev if e[0] == "S"]
    assert [s[2] for s in starts][:2] == ["1.2", "fail"]  # LPT head, then the job that fits the gap
    busy = peak = 0
    for e in ev:
        if e[0] == "S":
            busy += int(e[1])
        elif e[0] == "E":
            busy -= int(e[1])
        peak = max(peak, busy)
    assert 0 < peak <= 10
    assert [e for e in ev if e[0] == "up"] == [["up"], ["up", "--down"]]
    text = b.summary().read_text()
    for jid in ("j1", "j2", "j3", "j4"):
        assert re.search(rf"\| {jid} \|", text)
    assert "vCPU·h bought" in text and "used (sum" in text and "spend ~$" in text
    done = [ln.split("\t") for ln in (tmp_path / "q.done.tsv").read_text().splitlines()]
    assert {d[0]: d[8] for d in done} == {"j1": "0", "j2": "0", "j3": "0", "j4": "7"}
    assert not [ln for ln in b.queue.read_text().splitlines() if ln.strip()]
    sar = list(b.summary().parent.glob(f"{b.summary().stem}/sar.txt"))
    assert sar and sar[0].read_text().strip() == "sar stub"


def test_a_silent_job_is_killed_and_the_batch_goes_on(tmp_path):
    b = Batch(tmp_path)
    b.add("a", 2, 50, "stall")
    b.add("b", 2, 1, "0.3")
    r = b.sh("run", env={"SP2_BATCH_STALL_S": "2"}, timeout=60)
    assert r.returncode == 0, r.stdout + r.stderr
    done = {d.split("\t")[0]: d.split("\t") for d in (tmp_path / "q.done.tsv").read_text().splitlines()}
    assert done["j1"][8] == "124" and done["j1"][10] == "stalled" and done["j2"][8] == "0"
    assert [ln for ln in b.lines() if ln.startswith("up")] == ["up", "up --down"]


def test_keep_skips_down(tmp_path):
    b = Batch(tmp_path)
    b.add("a", 2, 1, "0.2")
    assert b.sh("run", "--keep", timeout=60).returncode == 0
    assert [ln for ln in b.lines() if ln.startswith("up")] == ["up"]


def test_interrupt_kills_children_summarises_and_downs(tmp_path):
    import signal
    import time

    b = Batch(tmp_path)
    b.add("a", 2, 50, "stall")
    p = subprocess.Popen(["bash", str(BATCH), "run"], env=b.env, cwd=ROOT, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
    for _ in range(100):
        if any(ln.startswith("S") for ln in b.lines()):
            break
        time.sleep(0.1)
    p.send_signal(signal.SIGTERM)
    out, _ = p.communicate(timeout=30)
    assert p.returncode == 130 and "summary" in out
    assert [ln for ln in b.lines() if ln.startswith("up")] == ["up", "up --down"]
    assert "killed" in b.summary().read_text()
    assert "j1" in b.queue.read_text()  # an interrupted job stays queued


def _wait(pred, timeout=20.0):
    import time

    t0 = time.time()
    while time.time() - t0 < timeout:
        if pred():
            return True
        time.sleep(0.05)
    return False


def _popen(b, *args, env=None):
    return subprocess.Popen(
        ["bash", str(BATCH), "run", *args], env={**b.env, **(env or {})}, cwd=ROOT,
        stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True,
    )


def _peak(events):
    busy = peak = 0
    for e in events:
        if e[0] == "S":
            busy += int(e[1])
        elif e[0] == "E":
            busy -= int(e[1])
        peak = max(peak, busy)
    return peak


def _done(tmp_path):
    return [ln.split("\t") for ln in (tmp_path / "q.done.tsv").read_text().splitlines()]


def test_a_job_added_mid_run_is_scheduled_without_follow(tmp_path):
    b = Batch(tmp_path)
    b.add("a", 2, 5, "1.5")
    p = _popen(b)
    assert _wait(lambda: any(ln.startswith("S") for ln in b.lines()))
    b.add("b", 2, 5, "0.3")  # the run is going: the scheduler re-reads the queue
    out, _ = p.communicate(timeout=60)
    assert p.returncode == 0, out
    assert sorted(ln.split()[2] for ln in b.lines() if ln.startswith("S")) == ["0.3", "1.5"]
    assert {d[0]: d[8] for d in _done(tmp_path)} == {"j1": "0", "j2": "0"}
    assert [ln for ln in b.lines() if ln.startswith("up")] == ["up", "up --down"]
    assert "| j2 |" in b.summary().read_text()  # the summary lists late jobs too


def test_follow_waits_for_new_jobs_then_ends(tmp_path):
    import time

    b = Batch(tmp_path)
    b.add("a", 2, 5, "0.2")
    p = _popen(b, "--follow", "2", env={"SP2_BATCH_MIN_S": "1"})  # "2 minutes" = 2 s here
    assert _wait(lambda: any(ln.startswith("E") for ln in b.lines()))
    t_drained = time.time()
    time.sleep(0.8)
    assert p.poll() is None  # drained, but still waiting
    b.add("b", 2, 5, "0.2")
    out, _ = p.communicate(timeout=60)
    assert p.returncode == 0, out
    assert [ln.split()[2] for ln in b.lines() if ln.startswith("S")] == ["0.2", "0.2"]
    assert time.time() - t_drained >= 2.5  # the wait restarts when the second job drains
    assert [ln for ln in b.lines() if ln.startswith("up")] == ["up", "up --down"]


def test_follow_on_an_empty_queue_waits_for_the_first_job_before_booting(tmp_path):
    import time

    b = Batch(tmp_path)
    p = _popen(b, "--follow", "5", env={"SP2_BATCH_MIN_S": "1"})
    time.sleep(0.5)
    assert p.poll() is None and not b.lines()  # nothing booted for an empty queue
    b.add("a", 2, 5, "0.2")
    out, _ = p.communicate(timeout=60)
    assert p.returncode == 0, out
    assert [ln for ln in b.lines() if ln.startswith("up")] == ["up", "up --down"]


def test_dir_is_the_jobs_cwd_and_the_ref_resolves_there(tmp_path):
    repo = (tmp_path / "other").resolve()
    repo.mkdir()
    git = ["git", "-C", str(repo), "-c", "user.name=t", "-c", "user.email=t@t"]
    subprocess.run([*git, "init", "-q"], check=True)
    subprocess.run([*git, "commit", "-q", "--allow-empty", "-m", "x"], check=True)
    sha = subprocess.run([*git, "rev-parse", "HEAD"], capture_output=True, text=True).stdout.strip()
    b = Batch(tmp_path)
    r = b.sh("add", "--dir", str(repo / "."), "a", "HEAD", "2", "5", "out", "0.2")
    assert r.returncode == 0, r.stderr
    b.add("b", 2, 4, "0.3")  # default: the checkout add runs in
    rows = [ln.split("\t") for ln in b.queue.read_text().splitlines()]
    assert rows[0][2] == sha and rows[0][7] == str(repo) and rows[1][7] == str(ROOT.resolve())
    assert b.sh("add", "--dir", str(tmp_path), "a", "HEAD", "1", "1", "out", "1").returncode == 2  # not a checkout
    assert b.sh("run", timeout=60).returncode == 0
    cwds = {ln.split()[1]: ln.split()[2] for ln in b.lines() if ln.startswith("C ")}
    assert cwds == {"0.2": str(repo), "0.3": str(ROOT.resolve())}


def test_old_seven_column_lines_still_parse(tmp_path):
    b = Batch(tmp_path)
    b.queue.write_text("j1\told\t@work\t2\t5\tout\t0.2\n#c\nj2\told\t@work\t2\t4\t-\t0.3\n")
    out = b.sh("list").stdout
    assert "j1" in out and "j2" in out
    assert b.sh("run", timeout=60).returncode == 0
    cwds = {ln.split()[1]: ln.split()[2] for ln in b.lines() if ln.startswith("C ")}
    assert cwds == {"0.2": str(ROOT.resolve()), "0.3": str(ROOT.resolve())}  # no column 8: the runner's checkout
    done = _done(tmp_path)
    assert [d[8] for d in done] == ["0", "0"] and all(len(d) == 11 and d[7] == "" for d in done)


def test_slot_cap_holds_under_live_adds(tmp_path):
    b = Batch(tmp_path)
    b.add("a", 6, 9, "1.5")
    p = _popen(b)
    assert _wait(lambda: any(ln.startswith("S") for ln in b.lines()))
    for owner, n in (("b", 6), ("c", 4), ("d", 4), ("e", 6)):
        b.add(owner, n, 5, "0.4")
    out, _ = p.communicate(timeout=60)
    assert p.returncode == 0, out
    ev = [ln.split() for ln in b.lines()]
    assert len([e for e in ev if e[0] == "S"]) == 5 and _peak(ev) <= 10
    assert not [ln for ln in b.queue.read_text().splitlines() if ln.strip()]


def test_status_running_list_and_the_underuse_nudge(tmp_path):
    b = Batch(tmp_path)
    b.add("a", 2, 5, "7")  # 2 of 10 slots for 7 s; a "minute" is 1 s here, so the nudge fires after > 3 s
    p = _popen(b, env={"SP2_BATCH_MIN_S": "1"})
    assert _wait(lambda: any(ln.startswith("S") for ln in b.lines()))
    assert _wait(lambda: (b.run_dir() / "status").exists())
    assert "busy=2 slots=10" in (b.run_dir() / "status").read_text()
    out = b.sh("list", "--running").stdout
    assert "busy 2/10 slots, 1 running, 0 queued" in out and "j1" in out and "elapsed" in out
    log, _ = p.communicate(timeout=60)
    assert "cloud-batch: box underused (busy 2/10): add jobs" in log
    assert "no run in progress" in b.sh("list", "--running").stdout
