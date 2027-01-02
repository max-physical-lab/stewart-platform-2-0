"""host/served/jobs.py, the Move jobs' journal: the intent on disk (fsynced) before the Go's install, a refusal when it cannot be, the four
statuses a lookup tells apart, an earlier boot's intent that never ended is `unknown` for good, a torn last line, `not_found` with the
journal's coverage, the hold's and the watchdog's outcome rows, and the CLI's `job` command line."""

from hwc.serve.control import admission
import json
import threading
import time
from types import SimpleNamespace

import numpy as np
import pytest

from host.base.buildid import BUILD
from host.base.clock import Clock
from host.base.linkvocab import Status
from host.base.refused import JOURNAL_LATE, SETPOINT_MOVED
from hwc.serve.refused import Refused
from host.base.rigdata import PARK_POSE, PARK_TOL
from host.base.tracking import MOVE_TOL_DEG, MOVE_TOL_MM
from host.cal import calhist
from host.client import cli
from host.contract.verbtable import VERBS as verbs
from host.rules.planning import Plan
from hwc.ops import appendlog
from host.served import jobs, realcmd, realhold, realmove
from hwc.serve.machine import jobs as hwc_jobs
from host.served.realmove import Go
from host.session import powerverb
from host.session.host import Hold
from host.session.streammode import Stream
from tests.built import home, rig
from tests.livestub import (
    LeaseStub,
    admitted,
    host_stub,
    live_stub,
    real_live,
    resting_machine,
    session_stub,
    stops_for,
)

BY = {"page": 1, "role": "agent"}
TARGET = [0.0, 0.0, 30.0, 0.0, 0.0, 0.0]


def _intent(j: jobs.Journal, go=None, target=TARGET) -> Go:
    go = go or Go(SimpleNamespace(T=1.0))
    j.intent(go, BY, list(target), "d", False)
    return go


def status_of(j: jobs.Journal, job: str) -> str:
    return j.record(job)["status"]


def _id(of: Go | hwc_jobs.JobRefused) -> str:
    assert of.job is not None
    return of.job


def mover(monkeypatch, tmp_path, drive=None):
    """A RealLive (its own constructor) whose move plans at once (no certification worker), with its journal at tmp_path/jobs.jsonl and
    `drive` for its install (None: its own): (live, what it told its page)."""
    p = SimpleNamespace(signature="sig", rig=rig(), rate=1.0, home=home())
    host = host_stub(trim_frozen=False, setpoint=p.home.copy())
    machine = resting_machine(status=lambda: Status(np.zeros(6), np.zeros(6), state="on"))
    s = session_stub(host=host, machine=machine)
    s.require_on = lambda *a, **k: None
    s.ready = lambda: [p]
    s.plan_start = lambda: host.setpoint.copy()
    s.runner.rate = 1.0
    told: list = []
    live = real_live(s, told.append, lease=LeaseStub(holder=1))
    live.vision, live.stops, live.session, live.planning, live.wall = None, stops_for(live), s, None, None
    live.jobs = jobs.Journal(tmp_path / "jobs.jsonl")
    monkeypatch.setattr(realmove.zerogate, "drive_gate", lambda *a, **k: None)
    monkeypatch.setattr(realmove.certify, "planner", lambda sig: SimpleNamespace())
    monkeypatch.setattr(
        realmove, "ask", lambda worker, name, start, target, *a, **k: Plan(start, target, 1.0, 1.0, None)
    )
    monkeypatch.setattr(live, "drive", drive or live.drive)
    return live, told


def _move(live, z=33.5):
    msg = {"type": "move", "target": [0, 0, z, 0, 0, 0], "speed": 0.5}
    with admitted(live, dict(msg)):
        realmove.start(live, 1, msg)


def refused_move(live, told) -> dict:
    """The refusal the page hears of a Move that ran as the command queue runs it: under the lease it was sent with."""
    msg = {"type": "move", "target": [0, 0, 33.5, 0, 0, 0], "speed": 0.5}
    admission.stamp(live, msg, 1)
    assert live.run_command(1, msg) is not None
    (refused,) = [m for m in told if m["type"] == "refused"]
    return refused


def test_the_intent_is_fsynced_before_the_go_is_installed_and_the_reply_names_the_job(monkeypatch, tmp_path):
    events: list = []
    fsync = calhist.os.fsync
    monkeypatch.setattr(calhist.os, "fsync", lambda fd: (fsync(fd), events.append("fsync"))[0])

    def drive(page, mode, rec=None, since=None, work=None, action="move", rate_deg_s=None):
        on_disk = appendlog.read_log(tmp_path / "jobs.jsonl")
        events.append(("install", [(r["job"], r["event"]) for r in on_disk]))
        live.jobs.placed(mode, live.session)

    live, told = mover(monkeypatch, tmp_path, drive)
    _move(live)
    (planned,) = [m for m in told if m["type"] == "planned"]
    job = planned["job"]
    assert events == ["fsync", ("install", [(job, "intent")])]
    assert planned["dry"] is False and status_of(live.jobs, job) == "running"


def test_a_dry_move_is_no_job(monkeypatch, tmp_path):
    live, told = mover(monkeypatch, tmp_path, lambda *a, **k: pytest.fail("a dry move installs nothing"))
    realmove.start(live, 1, {"type": "move", "target": [0, 0, 33.5, 0, 0, 0], "dry": True})
    assert "job" not in told[-1] and not (tmp_path / "jobs.jsonl").exists()


def test_an_intent_the_journal_cannot_save_refuses_the_move_before_its_install_naming_the_journal(
    monkeypatch, tmp_path
):
    (tmp_path / "file").write_text("")
    live, told = mover(monkeypatch, tmp_path, lambda *a, **k: pytest.fail("installed with no intent on disk"))
    live.jobs = jobs.Journal(tmp_path / "file" / "jobs.jsonl")  # (its folder is a file: the append fails)
    with pytest.raises(hwc_jobs.JobRefused) as e:
        _move(live)
    assert "job journal" in str(e.value) and str(tmp_path / "file" / "jobs.jsonl") in str(e.value)
    refusal = verbs.refusal({"type": "move"}, str(e.value), 1, "real")
    assert refusal["code"] == e.value.code == "journal_unsaved" and "nothing was sent" in refusal["message"]
    assert "make the file writable, then give the move again" in refusal["message"]
    record = live.jobs.record(_id(e.value))
    assert record["status"] == "not_sent" and all("unsaved" in r for r in record["evidence"])
    assert not [m for m in told if m["type"] == "planned"]


def test_the_refusal_of_a_journaled_move_carries_its_job(monkeypatch, tmp_path):
    """run_command: a refusal after the id was given (the install's: the lease moved on) says the job, which reads not_sent."""

    def drive(*a, **k):
        raise ValueError("not run: the lease moved on while it was certified")

    live, told = mover(monkeypatch, tmp_path, drive)
    refused = refused_move(live, told)
    assert refused["re"] == "move" and refused["job"]
    record = live.jobs.record(refused["job"])
    assert record["status"] == "not_sent" and "lease moved on" in record["reason"]


def test_a_move_refused_at_its_install_for_its_setpoint_keeps_that_code_beside_its_job(monkeypatch, tmp_path):
    """The code is what a recorder asks again on (host/analysis/recdrive.py), so a refusal that is given a job may not lose it."""

    def drive(*a, **k):
        raise Refused("not run: the machine moved while it was certified", code=SETPOINT_MOVED)

    live, told = mover(monkeypatch, tmp_path, drive)
    refused = refused_move(live, told)
    assert refused["code"] == SETPOINT_MOVED and status_of(live.jobs, refused["job"]) == "not_sent"


def test_a_wedged_disk_refuses_within_the_bound_and_its_late_intent_never_reads_as_sent(monkeypatch, tmp_path):
    gate = threading.Event()
    real = appendlog.append_log
    monkeypatch.setattr(appendlog, "append_log", lambda path, row: (gate.wait(5.0), real(path, row)))
    monkeypatch.setattr(hwc_jobs, "INTENT_WAIT_S", 0.05)
    j = jobs.Journal(tmp_path / "jobs.jsonl")
    with pytest.raises(hwc_jobs.JobRefused, match="not done within 0.05 s") as e:
        _intent(j)
    assert e.value.code == JOURNAL_LATE  # (a disk that has not answered: #1944)
    assert "give the move again" in str(e.value) and "writable" not in str(e.value)
    assert not (tmp_path / "jobs.jsonl").exists()  # (refused while the disk was still wedged)
    gate.set()
    deadline = time.monotonic() + 5.0
    while len(appendlog.read_log(tmp_path / "jobs.jsonl")) < 2:
        assert time.monotonic() < deadline, "the late rows were never written"
        time.sleep(0.01)
    assert [r["event"] for r in appendlog.read_log(tmp_path / "jobs.jsonl")] == ["intent", "refused"]
    assert status_of(jobs.Journal(tmp_path / "jobs.jsonl"), _id(e.value)) == "not_sent"  # (a restart reads it so too)


@pytest.mark.parametrize(
    "msg, why",
    [({"type": "power", "action": "release"}, "release"), ({"type": "mode", "mode": "idle"}, "mode idle")],
)
def test_a_release_or_mode_idle_queued_while_the_intent_is_saved_refuses_the_move(monkeypatch, tmp_path, msg, why):
    live, told = mover(monkeypatch, tmp_path)
    real = appendlog.append_log

    def append(path, row):
        if row["event"] == "intent":
            admission.stamp(live, dict(msg), 1)
        real(path, row)

    monkeypatch.setattr(appendlog, "append_log", append)
    with pytest.raises(hwc_jobs.JobRefused, match=f"^not run: superseded by {why}$") as e:
        _move(live)
    record = live.jobs.record(_id(e.value))
    assert (record["status"], record["reason"]) == ("not_sent", f"not run: superseded by {why}")
    assert not told and live.planning is None and isinstance(live.session.host.mode, Hold)


def test_the_four_statuses(tmp_path):
    path = tmp_path / "jobs.jsonl"
    old = jobs.Journal(path)
    unknown, ended, refused = _intent(old), _intent(old), _intent(old)
    old.placed(ended, "session")
    old.ended(ended, {"outcome": "done", "t": 1.0}, stopped=False, pose=TARGET)
    old.refused(refused, "not run: a Stop came")
    flushed(old)
    now = jobs.Journal(path)  # (the hub restarted)
    running = _intent(now)
    got = {_id(g): status_of(now, _id(g)) for g in (unknown, ended, refused, running)}
    assert got == {_id(unknown): "unknown", _id(ended): "ended", _id(refused): "not_sent", _id(running): "running"}
    assert now.record(_id(ended))["outcome"] == "done" and now.record(_id(ended))["stopped"] is False


def test_an_earlier_boots_intent_stays_unknown_after_a_later_move_to_the_same_target_ends_done(tmp_path):
    path = tmp_path / "jobs.jsonl"
    a = _intent(jobs.Journal(path))  # killed after A's intent: no outcome ever comes from that boot
    later = jobs.Journal(path)
    b = _intent(later)
    later.placed(b, "session")
    later.ended(b, {"outcome": "done", "t": 2.0}, stopped=False, pose=TARGET)
    assert _id(a).split("-")[0] != _id(b).split("-")[0]  # (a boot of its own)
    assert (status_of(later, _id(a)), status_of(later, _id(b))) == ("unknown", "ended")
    assert [r["event"] for r in later.record(_id(a))["evidence"]] == ["intent"]
    flushed(later)
    assert status_of(jobs.Journal(path), _id(a)) == "unknown"


def test_a_torn_last_line_is_left_out_and_the_next_row_starts_its_own(tmp_path):
    path = tmp_path / "jobs.jsonl"
    old = jobs.Journal(path)
    a = _intent(old)
    flushed(old)
    with open(path, "a", encoding="utf-8") as f:
        f.write('{"job": "x-9", "boot": "x", "event": "outc')  # (the crash cut this row)
    now = jobs.Journal(path)
    b = _intent(now)
    rows = appendlog.read_log(path)
    assert [(r["job"], r["event"]) for r in rows] == [(_id(a), "intent"), (_id(b), "intent")]
    listed = now.recent(10)
    assert [r["job"] for r in listed["jobs"]] == [_id(b), _id(a)] and listed["journal"]["jobs"] == 2


def test_a_line_with_a_bad_byte_is_left_out_and_every_other_row_is_read(tmp_path):
    path = tmp_path / "jobs.jsonl"
    old = jobs.Journal(path)
    a = _intent(old)
    flushed(old)
    with open(path, "ab") as f:
        f.write(b'{"job": "x-9", "boot": "x", "event": "int\xffent"}\n')
    b = _intent(old)
    flushed(old)
    now = jobs.Journal(path)
    assert (status_of(now, _id(a)), status_of(now, _id(b))) == ("unknown", "unknown")
    listed = now.recent(10)["journal"]
    assert listed["jobs"] == 2 and "unread" not in listed


def test_an_unknown_id_is_not_found_with_the_journals_coverage_never_a_guess(tmp_path):
    j = jobs.Journal(tmp_path / "jobs.jsonl")
    near = _intent(j)
    with pytest.raises(ValueError) as e:
        j.record(_id(near) + "0")
    refusal = verbs.refusal({"type": "job", "job": _id(near) + "0"}, str(e.value), 1, "real")
    assert refusal["code"] == "not_found" and str(tmp_path / "jobs.jsonl") in refusal["message"]
    assert "1 jobs since " in refusal["message"] and _id(near) not in refusal["message"].replace(_id(near) + "0", "")


@pytest.mark.parametrize("own", [0, 1])
def test_a_not_found_says_that_the_earlier_rows_were_not_read_and_why(monkeypatch, tmp_path, own):
    path = tmp_path / "jobs.jsonl"
    old = jobs.Journal(path)
    earlier = _intent(old)
    flushed(old)
    now = jobs.Journal(path)
    for _ in range(own):
        _intent(now)

    def refuses(path):
        raise PermissionError(13, "Permission denied")

    monkeypatch.setattr(appendlog, "read_log", refuses)
    with pytest.raises(ValueError, match="^not_found: ") as e:
        now.record(_id(earlier))
    assert "the rows of earlier hub runs were not read" in str(e.value) and "Permission denied" in str(e.value)
    assert (f"{own} jobs since " if own else "holds no job") in str(e.value)


def test_the_list_is_newest_first_and_bounded(tmp_path):
    j = jobs.Journal(tmp_path / "jobs.jsonl")
    made = [_intent(j, target=[0.0, 0.0, 30.0 + i, 0.0, 0.0, 0.0]) for i in range(12)]
    listed = j.recent(hwc_jobs.LIST_N)
    assert [r["job"] for r in listed["jobs"]] == [_id(g) for g in made[::-1][: hwc_jobs.LIST_N]]
    assert listed["jobs"][0]["target"][2] == 41.0 and listed["jobs"][0]["by"] == BY and "note" not in listed
    _intent(j, target=[0.0, 0.0, 41.0, 0.0, 0.0, 0.0])
    assert j.recent(hwc_jobs.LIST_N)["note"] == hwc_jobs.SAME_TARGET


def test_power_rows_are_listed_newest_first_beside_the_jobs(tmp_path):
    """#2046: Enable, Release, Clear and Reboot leave a row (action, who, answer) that `job --list` shows."""
    j = jobs.Journal(tmp_path / "jobs.jsonl")
    j.power("enable", BY, "ok")
    j.power("release", {"page": None, "role": "host", "who": "recalibrate"}, "enable: not while on")
    listed = j.recent(10)
    assert [r["action"] for r in listed["power"]] == ["release", "enable"]
    assert listed["power"][1]["by"] == BY and listed["power"][1]["answer"] == "ok"
    assert listed["power"][0]["answer"] == "enable: not while on" and listed["jobs"] == []


def test_the_verb_answers_its_page_and_refuses_both_an_id_and_a_list(tmp_path):
    told: list = []
    live = live_stub(_out=told.append, jobs=jobs.Journal(tmp_path / "jobs.jsonl"))
    go = _intent(live.jobs)
    hwc_jobs.verb(live, 3, {"type": "job", "job": _id(go), "id": "q1"})
    hwc_jobs.verb(live, 3, {"type": "job", "list": 1, "id": "q2"})
    assert [(m["type"], m["to"], m["id"], m["ok"]) for m in told] == [("job", 3, "q1", True), ("job", 3, "q2", True)]
    assert told[0]["data"]["status"] == "running" and told[1]["data"]["jobs"][0]["job"] == _id(go)
    with pytest.raises(ValueError, match="not both"):
        hwc_jobs.verb(live, 3, {"type": "job", "job": _id(go), "list": 1})


def test_a_lookup_is_a_free_read_on_every_kind():
    (row,) = [v for v in verbs.rows() if v.type == "job"]
    assert (row.lease, row.observe, row.paused_ok, row.power, row.needs_device) == ("free", True, True, "any", False)
    assert all(("job", None) in verbs.policy_for(kind).free for kind in ("real", "emu"))


class _Plan:
    """A move's plan that ends at TARGET at T s."""

    T = 1.0
    end = np.array(TARGET)

    def __call__(self, t: float) -> np.ndarray:
        return np.array(TARGET)


def running(tmp_path, *, park: bool = False):
    """(its Go, the session it runs on, a live with its journal): a placed job whose plate is measured at its end on fresh reads."""
    go = Go(_Plan(), t0=0.0, park=park)
    host = host_stub(
        mode=go,
        power="on",
        t=5.0,
        sync=SimpleNamespace(theta=0.0, local=lambda t: t),
        enc=SimpleNamespace(t=np.full(6, 5.0)),
        measured=lambda: np.array(TARGET),
    )
    s = session_stub(host=host)
    live = real_live(s, lambda m: None)
    live.jobs = jobs.Journal(tmp_path / "jobs.jsonl")
    live.jobs.intent(go, BY, TARGET, "d", park)
    live.jobs.placed(go, s)
    return go, s, live


def test_the_hold_writes_the_outcome_with_stopped_and_the_frames_moved_names_the_job(tmp_path):
    go, s, live = running(tmp_path)
    realhold.locked(live, None, True, session=s)
    assert live.idle.moved == {"outcome": "done", "t": live.idle.moved["t"], "stopped": True, "job": _id(go)}
    record = live.jobs.record(_id(go))
    assert (record["status"], record["outcome"], record["stopped"]) == ("ended", "done", True)
    (outcome,) = [r for r in record["evidence"] if r["event"] == "outcome"]
    assert outcome["pose"] == TARGET and "judged" not in outcome
    assert (outcome["tol"], outcome["git"]) == ((MOVE_TOL_MM, MOVE_TOL_DEG), BUILD)


@pytest.mark.parametrize("released, want", [(True, "done"), (False, "short")])
def test_a_park_is_done_by_its_own_release_and_the_watchdog_skips_one_still_running(tmp_path, released, want):
    go, s, live = running(tmp_path, park=True)
    # each axis inside the rule that releases, 1.2 mm off in all; the plate, its drives off, sinks after it
    at = np.add(PARK_POSE, [0.7, 0.7, 0.7, 0, 0, 0])
    if released:
        go.parked = at
        s.host.measured = lambda: np.add(PARK_POSE, [0, 0, -5, 0, 0, 0])
    realhold.ended_unjudged(live)
    assert status_of(live.jobs, _id(go)) == "running"  # (still the host's mode)
    s.host.mode = Hold(np.array(TARGET), "idle")  # (a park's release: the mode replaced with no hold's verdict)
    realhold.ended_unjudged(live)
    record = live.jobs.record(_id(go))
    (outcome,) = [r for r in record["evidence"] if r["event"] == "outcome"]
    assert outcome["tol"] == PARK_TOL
    assert (record["status"], record["outcome"], outcome["judged"], outcome["park"]) == (
        "ended",
        want,
        "watchdog",
        True,
    )
    assert not released or outcome["pose"] == at.tolist()
    assert live.idle.moved is None  # (a park is no move the frames judge: #1117)


def test_a_job_whose_session_was_swapped_out_ends_stale(tmp_path):
    go, old, live = running(tmp_path)
    old.clock = Clock()  # (Session.close reads its file; the stub's has none)
    live.demote("the cable is pulled")
    assert old.host.mode is go and live.snapshot()[0] is not old  # (no one ends the mode of a closed session)
    realhold.ended_unjudged(live)
    record = live.jobs.record(_id(go))
    assert (record["status"], record["outcome"]) == ("ended", "stale") and "replaced" in record["evidence"][-1]["why"]


def _refuse(why: str):
    raise ValueError(why)


def _replaced_by_a_stream(live, s):
    since = s.host.setpoint.copy()
    live.drive(1, Stream.__new__(Stream), None, since)


ENDS = {
    "a guard trip": (
        lambda live, s: live.hold("guard trip: leg 2: stall trip (0x9D)"),
        "guard trip: leg 2: stall trip",
    ),
    "power release": (lambda live, s: powerverb.power(live, {"action": "release"}), "power release"),
    "motor power off": (lambda live, s: powerverb.power(live, {"action": "motor", "state": "off"}), "motor power off"),
    "mode idle": (lambda live, s: s.set_mode("idle"), "mode idle"),
    "mode move": (lambda live, s: realcmd.mode(live, "move"), "mode move"),
    "a stream": (_replaced_by_a_stream, "a stream took its place"),
}


@pytest.mark.parametrize("end", ENDS)
@pytest.mark.parametrize("watchdog_first", [False, True])
def test_the_outcome_says_what_ended_the_move(monkeypatch, tmp_path, end, watchdog_first):
    """`watchdog_first`: the watchdog's pass comes between the command that takes the Go off the host and the hold that follows it."""
    go, s, live = running(tmp_path)
    s.require_on = lambda *a, **k: None
    s.power_rules, s.machine.power = lambda *a: False, lambda *a: None  # (the rules let the release go)
    live.lease.holder = 1
    s.machine.motor_power = lambda level: SimpleNamespace(on=False, ms=0, dwell_ms=0)
    monkeypatch.setattr(realmove.zerogate, "drive_gate", lambda *a, **k: None)
    if watchdog_first:
        hold = live.hold
        monkeypatch.setattr(live, "hold", lambda *a, **k: (realhold.ended_unjudged(live), hold(*a, **k)))
    act, why = ENDS[end]
    act(live, s)
    realhold.ended_unjudged(live)
    record = live.jobs.record(_id(go))
    assert record["status"] == "ended" and why in record["evidence"][-1].get("why", "")


def test_a_release_refused_while_the_cranks_move_holds_the_move_and_its_outcome_says_so(tmp_path):
    go, s, live = running(tmp_path)
    s.drive_power = lambda *a, **k: _refuse("not while a crank moves")
    with pytest.raises(ValueError, match="a crank moves"):
        powerverb.power(live, {"action": "release"})
    assert live.jobs.record(_id(go))["evidence"][-1]["why"] == "power release"


def test_a_move_that_ran_its_length_says_no_reason(tmp_path):
    go, s, live = running(tmp_path)
    live.hold()
    (outcome,) = [r for r in live.jobs.record(_id(go))["evidence"] if r["event"] == "outcome"]
    assert outcome["outcome"] == "done" and "why" not in outcome


@pytest.mark.parametrize(
    "argv, msg",
    [
        (["job"], {"type": "job"}),
        (["job", "--list"], {"type": "job"}),
        (["job", "--list", "3"], {"type": "job", "list": 3}),
        (["job", "abc-1"], {"type": "job", "job": "abc-1"}),
    ],
)
def test_the_command_line(argv, msg):
    assert cli.message(cli.parser().parse_args(argv)) == msg


def flushed(j: jobs.Journal) -> None:
    """Until every row this journal handed its writer is on disk."""
    deadline = time.monotonic() + 5.0
    while any("unsaved" in row for record in j.recent(1000)["jobs"] for row in record["evidence"]):
        assert time.monotonic() < deadline, "rows not written"
        time.sleep(0.005)


def test_rows_are_json_lines_with_the_contracts_fields(tmp_path):
    j = jobs.Journal(tmp_path / "jobs.jsonl")
    go = _intent(j)
    j.placed(go, "session")
    j.ended(go, {"outcome": "short", "t": 3.0}, stopped=False, pose=TARGET)
    flushed(j)
    rows = [json.loads(line) for line in (tmp_path / "jobs.jsonl").read_text().splitlines()]
    assert [r["event"] for r in rows] == ["intent", "outcome"]
    for r in rows:
        assert {"job", "boot", "kind", "t", "by", "target", "digest", "event"} <= r.keys() and r["kind"] == "move"
    assert (rows[1]["outcome"], rows[1]["stopped"], rows[1]["pose"]) == ("short", False, TARGET)


def test_a_row_a_full_disk_refused_is_saved_with_the_next_one_in_order(monkeypatch, tmp_path):
    j = jobs.Journal(tmp_path / "jobs.jsonl")
    first = _intent(j)
    j.placed(first, "session")
    real, full = appendlog.append_log, [True]

    def append(path, row):
        if full:
            raise OSError(28, "No space left on device")
        real(path, row)

    monkeypatch.setattr(appendlog, "append_log", append)
    j.ended(first, {"outcome": "done", "t": 1.0}, stopped=False, pose=TARGET)
    deadline = time.monotonic() + 5.0
    while "No space left" not in j.record(_id(first))["evidence"][-1]["unsaved"]:
        assert time.monotonic() < deadline, "the failed write was never said"
        time.sleep(0.005)
    full.clear()
    second = _intent(j)
    assert "unsaved" not in j.record(_id(first))["evidence"][-1]
    rows = appendlog.read_log(tmp_path / "jobs.jsonl")
    assert [(r["job"], r["event"]) for r in rows] == [
        (first.job, "intent"),
        (first.job, "outcome"),
        (second.job, "intent"),
    ]
    assert status_of(jobs.Journal(tmp_path / "jobs.jsonl"), _id(first)) == "ended"  # (after a restart too)


def test_a_row_written_but_not_synced_is_written_again_and_shown_once(monkeypatch, tmp_path):
    j = jobs.Journal(tmp_path / "jobs.jsonl")
    go = _intent(j)
    j.placed(go, "session")
    fsync, broken = calhist.os.fsync, [True]

    def sync(fd):
        if broken:
            broken.pop()
            raise OSError(5, "Input/output error")
        fsync(fd)

    monkeypatch.setattr(calhist.os, "fsync", sync)
    j.ended(go, {"outcome": "done", "t": 1.0}, stopped=False, pose=TARGET)
    _intent(j)
    flushed(j)
    assert [r["event"] for r in appendlog.read_log(tmp_path / "jobs.jsonl")] == [
        "intent",
        "outcome",
        "outcome",
        "intent",
    ]
    after = jobs.Journal(tmp_path / "jobs.jsonl").record(_id(go))
    assert [r["event"] for r in after["evidence"]] == ["intent", "outcome"]


def _shut_down(live, s) -> None:
    s.close = lambda stop: None
    live.end.shutdown()


def test_an_orderly_shutdown_ends_every_open_job_with_its_reason_and_its_rows_are_on_disk(monkeypatch, tmp_path):
    go, s, live = running(tmp_path)
    cut, dropped, waiting = (_intent(live.jobs) for _ in range(3))
    live.jobs.placed(cut, s)
    live.jobs.placed(dropped, s)
    cut.cut, dropped.dropped = "power release", "trajectory_refused: discontinuous start"
    real = appendlog.append_log
    monkeypatch.setattr(appendlog, "append_log", lambda path, row: (time.sleep(0.05), real(path, row)))
    _shut_down(live, s)
    after = jobs.Journal(tmp_path / "jobs.jsonl")  # (the hub restarted: what is on disk as the shutdown returns)
    ends = {name: after.record(_id(g))["evidence"][-1] for name, g in (("run", go), ("cut", cut), ("dropped", dropped))}
    assert {name: (e["event"], e.get("outcome"), e.get("why")) for name, e in ends.items()} == {
        "run": ("outcome", "stale", "the hub shut down: where the plate stopped is not known"),
        "cut": ("outcome", "stale", "power release"),
        "dropped": ("outcome", "dropped", "trajectory_refused: discontinuous start"),
    }
    never = after.record(_id(waiting))
    assert (never["status"], never["reason"]) == ("not_sent", "not run: the hub shut down")


def test_an_end_told_just_before_the_shutdown_is_on_disk_when_it_returns(monkeypatch, tmp_path):
    go, s, live = running(tmp_path)
    real = appendlog.append_log
    monkeypatch.setattr(appendlog, "append_log", lambda path, row: (time.sleep(0.2), real(path, row)))
    live.jobs.ended(go, {"outcome": "done", "t": 1.0}, stopped=False, pose=TARGET)
    _shut_down(live, s)
    record = jobs.Journal(tmp_path / "jobs.jsonl").record(_id(go))
    assert (record["status"], record.get("outcome")) == ("ended", "done")


def test_a_wedged_disk_holds_the_shutdown_no_longer_than_its_bound_and_is_said(monkeypatch, tmp_path, caplog):
    go, s, live = running(tmp_path)
    gate, real = threading.Event(), appendlog.append_log
    monkeypatch.setattr(appendlog, "append_log", lambda path, row: (gate.wait(20.0), real(path, row)))
    monkeypatch.setattr(jobs, "CLOSE_WAIT_S", 0.1)
    t0 = time.monotonic()
    try:
        _shut_down(live, s)
        assert time.monotonic() - t0 < 5.0
        assert any("not done within 0.1 s" in r.getMessage() for r in caplog.records)
    finally:
        gate.set()
