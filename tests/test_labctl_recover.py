"""tools/labctl.py recovery (review round 1): withdraw stops a queued waiter under the admit lock and refuses a request admitted meanwhile; a
waiter writes its ticket only inside the admit lock; a log path with an apostrophe is read. Real lane (temp SP2_LANE_DIR), no other Mac."""

import importlib.util
import subprocess
import sys
import time
from pathlib import Path

from tests.lane_harness import reaped  # noqa: F401 — autouse: lanes torn down at the end
from tests.test_labctl import Lab
from tests.waiting import first_value

ROOT = Path(__file__).resolve().parent.parent


def _load(name: str):
    """tools/<name>.py by file (tools/ is not a package)."""
    spec = importlib.util.spec_from_file_location(name, ROOT / "tools" / f"{name}.py")
    assert spec is not None and spec.loader is not None
    mod = importlib.util.module_from_spec(spec)
    sys.modules[name] = mod
    spec.loader.exec_module(mod)
    return mod


labctl_hosts = _load("labctl_hosts")  # (labctl_ctl and labctl import it by name: load it first)
labctl_ctl = _load("labctl_ctl")
labctl = _load("labctl")
MacHost = labctl_hosts.MacHost


def queued(lab: Lab, pid: int) -> dict:
    return first_value(lambda: next((q for q in lab.status()["oscar"]["queue"] if q["pid"] == pid), None), 30, f"{pid} queued")


def test_withdraw_stops_a_queued_waiter_and_refuses_a_request_already_gone(tmp_path, monkeypatch):
    lab = Lab(tmp_path, slots="1")
    monkeypatch.setenv("SP2_LANE_DIR", str(tmp_path / "lane"))
    holder = lab.lane("-m", "0.5", "1", "sleep", "60")
    waiter = lab.lane("-m", "0.5", "1", "sleep", "60")
    try:
        first_value(lambda: lab.running(holder.pid), 30, "the holder to take the slot")
        job = {"pid": waiter.pid, "ticket": queued(lab, waiter.pid)["ticket"]}
        h = MacHost("oscar", None)
        assert labctl_ctl.withdraw(h, job) == {"ok": True}
        waiter.wait(timeout=30)  # TERMed: it is gone, not a zombie that still holds its ticket
        assert not (tmp_path / "lane" / "queue" / job["ticket"]).exists()
        again = labctl_ctl.withdraw(h, job)
        assert again["ok"] is False and "admitted or gone" in again["why"], again
    finally:
        for p in (holder, waiter):
            p.kill()


def test_a_waiter_writes_its_ticket_only_inside_the_admit_lock(tmp_path):
    lab = Lab(tmp_path, slots="1")
    holder = lab.lane("-m", "0.5", "1", "sleep", "60")
    waiter = lab.lane("-m", "0.5", "1", "sleep", "60")
    locker = None
    try:
        first_value(lambda: lab.running(holder.pid), 30, "the holder to take the slot")
        ticket = tmp_path / "lane" / "queue" / queued(lab, waiter.pid)["ticket"]
        # another critical section (prio's rename, a withdrawal) holds the admit lock: the waiter must not touch its ticket meanwhile
        locker = subprocess.Popen(
            # $| = 1: "locked" must leave the pipe now; block-buffered, it sat in perl until the sleep ended and readline hung (Linux perl)
            [
                "perl",
                "-e",
                '$| = 1; open F, ">>", shift; use Fcntl ":flock"; flock(F, LOCK_EX) or die; print "locked\\n"; sleep 600',
                str(tmp_path / "lane" / "admit.lock"),
            ],
            stdout=subprocess.PIPE,
            text=True,
        )
        assert locker.stdout is not None
        assert locker.stdout.readline().strip() == "locked"
        before = ticket.stat().st_mtime_ns
        time.sleep(9)  # more than one waiter round (each round is a failed admit wait of SP2_LANE_ADMIT_S = 5 s, then a 2 s sleep)
        assert ticket.stat().st_mtime_ns == before, "the waiter rewrote its ticket outside the admit lock"
    finally:
        for p in (holder, waiter, locker):
            if p is not None:
                p.kill()


def test_log_of_a_path_with_an_apostrophe_is_read(tmp_path, monkeypatch, capsys):
    log = tmp_path / "it's a log.txt"
    log.write_text("first\nlast line\n")
    monkeypatch.setattr(labctl, "find_job", lambda ident: (MacHost("oscar", None), {"id": ident, "kind": "stage", "log": str(log)}))
    rc = labctl.cmd_log(type("A", (), {"id": "x", "tail": 5, "follow": False})())
    out = capsys.readouterr()
    assert rc == 0 and "last line" in out.out, (out.out, out.err)
