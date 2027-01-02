"""The `routines` verb's registry (host/served/realroutines.py) with a fake worker: single-flight with a trailing rerun, `superseded` and what follows
it, a compile the cancel mark passed, a stuck one, the answers' shape, save/get/delete through the store. The walk itself (certjobs routine_compile)
is tested with the real certify worker where the motion space exists (tests/test_routine_emu.py)."""

import threading
import time
from types import SimpleNamespace
from typing import Any

import numpy as np
import pytest
from hwc.serve.routines.model import Routine

from host import routines
from host.base import worker as worker_mod
from host.base.worker import CallFuture
from host.safety.accel import A_PLAN
from hwc.serve.routines import registry
from host.served import certjobs, realroutines
from host.served.realroutines import desk as Registry
from space.scene import home_pose
from tests.livestub import live_stub, session_stub

SINE = np.zeros((51, 6))
SINE[1:, 2] = 4.0 * np.sin(np.arange(1, 51) * 0.1)


class FakeWorker:
    """Calls are held until the test answers them (`answer`), the worker's `running` is the oldest unanswered call's id."""

    def __init__(self):
        self.calls, self.restarted, self._id, self.running = [], 0, 0, None

    def call(self, name, *args, progress=None):
        f = CallFuture()
        self._id += 1
        f.id = self._id
        self.calls.append((f, name, args, progress))
        self.running = self.running or f.id
        return f

    def restart(self):
        self.restarted += 1

    def answer(self, k: int, **kw):
        f, *_ = self.calls[k]
        if "exc" in kw:
            f.set_exception(kw["exc"])
        else:
            f.set_result(kw.get("result", fake_result()))
        self.running = None


def fake_result(rows=SINE):
    r = Routine(np.rint(rows * 1e6).astype("<i4"), 10_000)
    return {
        "samples": r.samples,
        "dt_us": r.dt_us,
        "recipe": {"gen": "sweep", "gen_ver": 1, "params": {}},
        "roundtrip": 0.0,
        "check": {"bad": None, "peak": 100.0, "cap": 200.0, "k": 1.0, "accel": 20_000.0},
    }


@pytest.fixture
def reg(monkeypatch, tmp_path):
    monkeypatch.setenv("SP2_ROUTINES_DIR", str(tmp_path / "routines"))
    monkeypatch.setenv("SP2_STATE_DIR", str(tmp_path / "state"))
    w = FakeWorker()
    monkeypatch.setattr(realroutines.certify, "planner", lambda sig: w)
    out = []
    session = session_stub(ready=lambda: (SimpleNamespace(signature="s", home=home_pose().tolist()),))
    session.runner.rate = 800.0  # (a compile is certified at the runner's rate)
    sink = [out.append]  # (the hub's send: a test swaps sink[0])
    live = live_stub(_out=lambda m: sink[0](m), session=session)
    r: Any = Registry(live)  # (the fakes ride on it: the tests read them as r.w, r.out and r.sink)
    r.w, r.out, r.sink = w, out, sink
    return r


def until(pred, what, secs=3.0):
    end = time.monotonic() + secs
    while not pred():
        assert time.monotonic() < end, f"timed out: {what}"
        time.sleep(0.005)


def msg(req, **kw):
    return {"type": "routines", "action": "compile", "gen": "sweep", "params": {}, "req": req, "id": f"cli-{req}", **kw}


def answers(reg, action):
    return [m for m in reg.out if m.get("action") == action]


def idle(reg):
    until(lambda: not reg.running, "the compile thread ends")


def test_a_compile_is_answered_later_to_its_page_with_the_routine_and_its_check(reg):
    reg.compile(7, msg(1))
    until(lambda: reg.w.calls, "the worker is asked")
    f, name, args, _ = reg.w.calls[0]
    assert name == "routine_compile" and args[0] == "sweep" and args[3] == 800.0 and args[2] == home_pose().tolist()
    assert answers(reg, "compiled") == []  # (the handler returned at once: nothing is answered before the worker is)
    reg.w.answer(0)
    idle(reg)
    (got,) = answers(reg, "compiled")
    assert (got["to"], got["id"], got["req"], got["ok"]) == (7, "cli-1", 1, True)
    d = got["data"]
    assert (
        d["n"] == 51
        and d["dt_us"] == 10_000
        and d["check"]["ampMax"] == pytest.approx(A_PLAN / 20_000, abs=1e-3)
        and len(d["id"]) == 64
        and d["preview"]["t"]
    )  # (the acceleration binds: min(1, cap/peak 2, A_PLAN/accel))


def test_a_newer_compile_supersedes_the_one_under_way_and_the_one_waiting_and_only_the_newest_is_answered(reg):
    reg.compile(7, msg(1))
    until(lambda: len(reg.w.calls) == 1, "request 1 is under way")
    reg.compile(7, msg(2))  # waits; 1 is told at once
    reg.compile(7, msg(3))  # replaces 2; 2 is told at once
    assert [(m["req"], m["ok"]) for m in answers(reg, "superseded")] == [(1, False), (2, False)]
    assert len(reg.w.calls) == 1  # (a compile under way is not interrupted, and nothing else is started beside it)
    reg.w.answer(0)  # 1 returns: dropped
    until(lambda: len(reg.w.calls) == 2, "request 3 runs next")
    assert answers(reg, "compiled") == []
    reg.w.answer(1)
    idle(reg)
    assert [m["req"] for m in answers(reg, "compiled")] == [3]


def test_nothing_is_answered_for_a_request_after_it_was_told_superseded(reg):
    reg.compile(7, msg(1))
    until(lambda: reg.w.calls, "under way")
    reg.compile(7, msg(2))
    reg.w.answer(0, exc=ValueError("bad parameters"))  # even a failure of the superseded one is dropped
    until(lambda: len(reg.w.calls) == 2, "2 runs")
    reg.w.answer(1)
    idle(reg)
    assert [(m["req"], m["action"]) for m in reg.out if m["action"] != "progress"] == [
        (1, "superseded"),
        (2, "compiled"),
    ]


def test_pages_do_not_supersede_each_other(reg):
    reg.compile(7, msg(1))
    reg.compile(8, msg(1))
    until(lambda: len(reg.w.calls) == 2, "both are under way")
    assert answers(reg, "superseded") == []
    reg.w.answer(0)
    reg.w.answer(1)
    idle(reg)
    assert sorted(m["to"] for m in answers(reg, "compiled")) == [7, 8]


def test_a_compile_the_cancel_mark_passed_while_it_queued_is_interrupted_not_a_bad_parameter(reg):
    reg.compile(7, msg(1))
    until(lambda: reg.w.calls, "under way")
    reg.w.answer(0, exc=ValueError(worker_mod.NOT_STARTED))
    idle(reg)
    (got,) = answers(reg, "interrupted")
    assert got["ok"] is False and "ask again" in got["error"] and answers(reg, "compiled") == []


def test_a_refused_compile_is_an_answer_with_the_reason_not_a_refusal(reg):
    reg.compile(7, msg(1))
    until(lambda: reg.w.calls, "under way")
    reg.w.answer(0, exc=ValueError("sweep: components: a row is needed"))
    idle(reg)
    (got,) = answers(reg, "compiled")
    assert got["ok"] is False and "components" in got["error"] and "data" not in got


def test_a_stuck_compile_restarts_the_worker_after_its_own_limit(reg, monkeypatch):
    monkeypatch.setattr(realroutines, "COMPILE_S", 0.05)
    reg.compile(7, msg(1))
    until(lambda: reg.w.calls, "under way")
    until(lambda: reg.w.restarted == 1, "the stuck worker is restarted")
    idle(reg)
    (got,) = answers(reg, "compiled")
    assert got["ok"] is False and "restarted" in got["error"]


def test_a_slow_compile_that_is_not_the_running_call_is_not_restarted(reg, monkeypatch):
    """A start's call is the one running (the compile queued behind it): restarting would kill the start's call."""
    monkeypatch.setattr(realroutines, "COMPILE_S", 0.05)
    reg.w.running = 99
    reg.compile(7, msg(1))
    until(lambda: answers(reg, "compiled"), "timed out")
    assert reg.w.restarted == 0


def test_progress_goes_to_the_asking_page_without_an_id_or_ok(reg):
    reg.compile(7, msg(1))
    until(lambda: reg.w.calls, "under way")
    reg.w.calls[0][3]("checking the trajectory in the motion space", 0.5)
    (p,) = answers(reg, "progress")
    assert (
        p["to"] == 7 and p["req"] == 1 and p["fraction"] == 0.5 and "id" not in p and "ok" not in p
    )  # (host.client ask waits on id/ok: a word of progress is not the answer)
    reg.w.answer(0)
    idle(reg)


def test_a_compile_that_is_not_a_generator_and_an_object_is_refused_at_once(reg):
    with pytest.raises(ValueError, match="gen"):
        reg.compile(7, {"type": "routines", "action": "compile", "gen": 3, "params": {}})
    with pytest.raises(ValueError, match="params"):
        reg.compile(7, {"type": "routines", "action": "compile", "gen": "sweep", "params": [1]})
    assert reg.running == {}


def test_save_stores_exactly_the_compiled_routine_and_get_and_delete_read_and_move_it(reg, tmp_path):
    reg.compile(7, msg(1))
    until(lambda: reg.w.calls, "under way")
    reg.w.answer(0)
    idle(reg)
    rid = answers(reg, "compiled")[0]["data"]["id"]
    reg.save(7, {"type": "routines", "action": "save", "name": "wobble", "compiled": rid, "id": "cli-9"})
    (saved,) = answers(reg, "saved")
    assert saved["data"]["id"] == rid and saved["data"]["name"] == "wobble" and saved["id"] == "cli-9"
    told = [m for m in reg.out if m["type"] == "runs"]  # (every page: the Recorder lists the new routine as unrun)
    assert "to" not in told[-1] and [(d["name"], d["state"]) for d in told[-1]["routines"]] == [("wobble", "unrun")]
    reg.list(7, {"id": "cli-12"})  # (the CLI's `routines list`: the catalogue, answered like get)
    (listed,) = answers(reg, "listed")
    assert listed["id"] == "cli-12" and [(d["name"], d["state"]) for d in listed["data"]["routines"]] == [
        ("wobble", "unrun")
    ]
    reg.get(7, {"name": "wobble", "id": "cli-10"})
    assert answers(reg, "got")[0]["data"]["routine"]["recipe"]["gen"] == "sweep"
    with pytest.raises(ValueError, match="already saved|taken"):
        reg.save(7, {"name": "wobble2", "compiled": rid})
    with pytest.raises(ValueError, match="no routine compiled"):
        reg.save(7, {"name": "x", "compiled": "0" * 64})
    reg.delete(7, {"name": "wobble", "id": "cli-11"})
    assert answers(reg, "deleted")[0]["data"] == {"name": "wobble"}
    assert [m for m in reg.out if m["type"] == "runs"][-1]["routines"] == []
    with pytest.raises(ValueError, match="routines get"):
        reg.get(7, {"name": "wobble"})
    with pytest.raises(ValueError, match="routines delete"):
        reg.delete(7, {"name": "wobble"})


def test_the_registry_keeps_the_last_few_compiles(reg, monkeypatch):
    monkeypatch.setattr(registry, "CACHE", 2)
    ids = []
    for k in range(3):
        rows = SINE * (k + 1) / 3
        reg.compile(7, msg(k))
        until(lambda k=k: len(reg.w.calls) == k + 1, "under way")
        reg.w.answer(k, result=fake_result(rows))
        until(lambda k=k: len(answers(reg, "compiled")) == k + 1, "answered")
        ids.append(answers(reg, "compiled")[k]["data"]["id"])
    assert list(reg.cache) == ids[1:]


def test_a_reply_that_cannot_be_sent_does_not_leave_the_page_without_a_compile_thread(reg):
    sent = []

    def flaky(m):
        if m["action"] == "compiled" and not sent:
            sent.append(m)
            raise OSError("socket")
        reg.out.append(m)

    reg.sink[0] = flaky
    reg.compile(7, msg(1))
    until(lambda: reg.w.calls, "under way")
    reg.w.answer(0)
    idle(reg)
    reg.compile(7, msg(2))
    until(lambda: len(reg.w.calls) == 2, "a later compile starts")
    reg.w.answer(1)
    idle(reg)
    assert [m["req"] for m in answers(reg, "compiled")] == [2]


def test_the_worker_job_never_reads_the_cancel_mark_as_its_own_cancel(monkeypatch):
    """Stop (or a later start) raises the worker's cancel mark above every call under way: call.cancelled() is then true for the compile, and the
    walk would report it as leaving the motion space. The job hands the walk a cancel that is never true."""
    seen = {}

    def walk(mover, scr, home, rate, params, cancelled, progress):
        seen["cancelled"] = cancelled()
        return {"bad": None, "peak": 1.0, "cap": 2.0, "k": 1.0, "accel": 0.0}

    monkeypatch.setattr(certjobs.admission, "script", walk)
    call = SimpleNamespace(cancelled=lambda: True, progress=lambda *a: None)
    job: Any = certjobs.Walks.routine_compile  # (called with fakes of the worker's state and call)
    got = job(
        SimpleNamespace(safety=SimpleNamespace(mover=object()), _remember=lambda key, walk: None),
        call,
        "waypoints",
        {"points": [{"z": 2.0, "move": 1.0, "dwell": 0.0}]},
        [0, 0, 0, 0, 0, 0],
        800.0,
    )
    assert (
        seen == {"cancelled": False}
        and got["check"]["bad"] is None
        and got["dt_us"] == 10_000
        and got["samples"].dtype == np.dtype("<i4")
    )
    assert got["recipe"]["gen"] == "waypoints" and got["roundtrip"] == pytest.approx(0.0, abs=0.01)
    assert (
        routines.compile_routine("waypoints", got["recipe"]["params"]).routine.id
        == Routine(got["samples"], got["dt_us"]).id
    )  # (the worker's table is the core's)


def test_two_threads_asking_at_once_leave_one_compile_under_way_and_the_newest_waiting(reg):
    barrier = threading.Barrier(8)

    def ask(k):
        barrier.wait()
        reg.compile(7, msg(k))

    ts = [threading.Thread(target=ask, args=(k,)) for k in range(8)]
    for t in ts:
        t.start()
    for t in ts:
        t.join()
    until(lambda: reg.w.calls, "one is under way")
    assert (
        len(reg.w.calls) == 1
        and len(answers(reg, "superseded")) == 7
        and len({m["req"] for m in answers(reg, "superseded")}) == 7
    )
    reg.w.answer(0)
    until(lambda: len(reg.w.calls) == 2, "the last waiting one runs")
    reg.w.answer(1)
    idle(reg)
    assert len(answers(reg, "compiled")) == 1


def test_a_compile_thread_that_cannot_start_leaves_no_compile_registered(reg, monkeypatch):
    def boom(*a, **k):
        raise RuntimeError("can't start new thread")

    monkeypatch.setattr(threading.Thread, "start", boom)
    with pytest.raises(RuntimeError):
        reg.compile(7, msg(1))
    assert reg.running == {}  # (the page's next compile starts a thread again, it does not queue behind a ghost)
