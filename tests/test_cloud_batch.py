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
    assert {d[0]: d[7] for d in done} == {"j1": "0", "j2": "0", "j3": "0", "j4": "7"}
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
    assert done["j1"][7] == "124" and done["j1"][9] == "stalled" and done["j2"][7] == "0"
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
