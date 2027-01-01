"""#235: a stopped calibration job reports exactly one job_stopped frame, on every host (the served machine's one implementation, RealLive: SIM,
emulator and REAL build it the same way). The report is sent by the one place that stops the job: the calrun.job.stop verb's handler, or a
Stop's cancel for a stop the verb did not make. Through the real command path: live.command -> the command loop -> realcmd -> calhandlers."""

import threading
import time

from host.calrun import caljobs
from host.served import realcmd
from tests.livestub import real_live, session_stub
from tests.livestub import LeaseStub

SELECTED_BY = ("host/*.py",)

REPORT = caljobs.stop_report(
    "cal-13", "lens fit", 0.42, True, 7, 8, "calibration job cal-13 stopped at lens fit 42%: rev 7 -> 8"
)
JOB_STOP = {"type": "calrun", "action": "job.stop"}


def _live(monkeypatch, report=REPORT):
    emitted: list = []
    monkeypatch.setattr(realcmd, "admit", lambda live, msg, page: True)
    monkeypatch.setattr(caljobs.LENS, "state", lambda: "idle")
    left = [report]  # the job is running until it is stopped: its report comes once (as the real job's does)

    def stop():
        return left.pop() if left else None

    monkeypatch.setattr(caljobs.JOBS, "stop", stop)
    monkeypatch.setattr(caljobs, "job_view", lambda: {"state": "stopped", "stage": "lens fit"})
    live = real_live(session_stub(), emitted.append, lease=LeaseStub(holder=1))
    live.vision = None
    return live, emitted


def _run(live, msg, emitted) -> None:
    assert live.command(msg, 1) is True
    loop = threading.Thread(target=live.commands_body, daemon=True)
    loop.start()
    deadline = time.monotonic() + 3.0
    while time.monotonic() < deadline and not emitted:  # the verb answers (its state reply at least)
        time.sleep(0.01)
    time.sleep(0.2)  # (what a Stop would add, were it sent: none)
    live.stop_loops()
    loop.join(3.0)


def _job_stopped(emitted: list) -> list:
    return [m for m in emitted if m.get("type") == "job_stopped"]


def test_a_job_stop_verb_sends_exactly_one_job_stopped_with_its_fields(monkeypatch):
    live, emitted = _live(monkeypatch)
    _run(live, JOB_STOP, emitted)
    frames = _job_stopped(emitted)
    assert len(frames) == 1, f"a stopped job reported {len(frames)} times: {emitted}"
    f = frames[0]
    assert (f["job"], f["stage"], f["written"], f["rev_before"], f["rev_after"]) == ("cal-13", "lens fit", True, 7, 8)
    assert f["message"] == REPORT["text"]


def test_a_job_stop_then_the_stops_cancel_sends_one_report_not_two(monkeypatch):
    live, emitted = _live(monkeypatch)
    _run(live, JOB_STOP, emitted)
    live.end.cancel_jobs()  # the card Stop's cancel after the verb: nothing is left running to report
    assert len(_job_stopped(emitted)) == 1, f"the report was sent twice: {emitted}"


def test_an_e_stop_that_cancels_a_running_job_sends_its_report(monkeypatch):
    live, emitted = _live(monkeypatch)  # no job.stop: the Stop alone cancels the job (the E-stop)
    live.end.cancel_jobs()
    frames = _job_stopped(emitted)
    assert len(frames) == 1 and frames[0]["job"] == "cal-13"


def test_every_host_builds_its_stop_admission_with_the_same_collaborators():
    """#235: SIM, emulator and REAL are one RealLive; the only StopAdmission( construction in host/ is its constructor, and it wires the job
    cancel (without it a stopped job is never reported). A new construction site is a new host: it must be named here, with its arguments."""
    import pathlib
    import re

    root = pathlib.Path(__file__).resolve().parents[1] / "host"
    sites = [
        str(p.relative_to(root.parent))
        for p in root.rglob("*.py")
        if re.search(r"(?<!class )\bStopAdmission\(", p.read_text(encoding="utf-8"))
    ]
    assert sites == ["host/served/reallive.py"], (
        f"StopAdmission is constructed at {sites}: each host must wire the same Stop collaborators"
    )
    src = (root / "served/reallive.py").read_text(encoding="utf-8")
    call = src[src.index("self.stops = StopAdmission(") :]
    call = call[: call.index("\n        )")]
    assert 'cancel=self.end.guarded(self.end.cancel_jobs, "stop-cancel")' in call, (
        "the RealLive constructor's StopAdmission does not wire the job cancel"
    )
