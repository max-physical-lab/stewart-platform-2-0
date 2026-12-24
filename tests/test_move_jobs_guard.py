"""What the Move jobs' journal (host/served/jobs.py) may never do to the machine's side, and the ends no hold judges: a disk that stalls keeps
neither the hold, the runner's lock nor the command thread; a journal that raises ends neither the hold's second half nor the watchdog; the
watchdog's own pass ends a job that left without a hold, with what the plate reads; and the real install's refusal, a park and the digest."""

import threading
import time

import numpy as np
import pytest

from host.cal import calhist
from host.served import jobs, realhold, realmove
from host.session.host import Hold
from tests.movejobs import TARGET, intent, job_id, move, mover, running

STALL_S = 10.0  # s the stalled disk holds a write when the test does not let it go: past every bound asked for here
SOON_S = 5.0  # s: a hang guard far under STALL_S, never a speed claim


@pytest.fixture
def stalled(monkeypatch):
    """`stalled()`: from now on every append of the journal waits, until the test's end or STALL_S; it returns the event set at the first."""
    release, reached = threading.Event(), threading.Event()
    real = calhist.append_log

    def append(path, row):
        reached.set()
        release.wait(STALL_S)
        real(path, row)

    def stall() -> threading.Event:
        monkeypatch.setattr(calhist, "append_log", append)
        return reached

    yield stall
    release.set()


def _raises(*a, **k):
    raise RuntimeError("the journal broke")


def _left(tmp_path, **kw):
    """A placed job whose Go left the host with no hold's verdict, as a power release or a park's own leaves it."""
    go, s, live = running(tmp_path, **kw)
    s.host.mode = Hold(np.array(TARGET), "idle")
    return go, s, live


def test_a_stalled_disk_does_not_keep_the_hold_or_the_runners_lock(tmp_path, stalled):
    go, s, live = running(tmp_path)
    stalled()
    stop = threading.Thread(target=live.hold, kwargs={"stopped": True}, daemon=True)
    stop.start()
    stop.join(SOON_S)
    assert not stop.is_alive(), "the hold waits for the disk, and a Release behind it with it"
    record = live.jobs.record(job_id(go))
    assert (record["status"], record["stopped"]) == ("ended", True)
    assert record["evidence"][-1]["unsaved"] == "not written yet"


def test_the_runners_lock_is_free_while_the_intent_waits_for_the_disk(monkeypatch, tmp_path, stalled):
    live, _ = mover(monkeypatch, tmp_path, lambda page, mode, *a, **k: live.jobs.placed(mode, live.session))
    monkeypatch.setattr(jobs, "INTENT_WAIT_S", 1.0)
    reached = stalled()
    refused: list = []

    def ask():
        with pytest.raises(jobs.JobRefused) as e:
            move(live)
        refused.append(e.value)

    asked = threading.Thread(target=ask, daemon=True)
    asked.start()
    assert reached.wait(SOON_S)
    lock = live.session.runner.lock
    free = lock.acquire(timeout=0.5)
    if free:
        lock.release()
    waiting = not refused
    asked.join(SOON_S)
    assert waiting and free, "a Stop's hold would wait for the intent's save"
    assert len(refused) == 1


def test_a_stalled_disk_keeps_the_command_thread_no_longer_than_the_products_own_bound(tmp_path, stalled):
    """INTENT_WAIT_S as it is: a Release waits behind this wait."""
    stalled()
    t0 = time.monotonic()
    with pytest.raises(jobs.JobRefused, match="journal_unsaved"):
        intent(jobs.Journal(tmp_path / "jobs.jsonl"))
    assert time.monotonic() - t0 < SOON_S


def test_a_journal_that_raises_leaves_the_hold_whole(monkeypatch, tmp_path):
    go, s, live = running(tmp_path)
    monkeypatch.setattr(live.jobs, "ended", _raises)
    finished: list = []
    after = realhold.after
    monkeypatch.setattr(realhold, "after", lambda *a, **k: (after(*a, **k), finished.append(True)))
    live.hold(stopped=True)
    assert isinstance(s.host.mode, Hold) and live.idle.moved["outcome"] == "done"
    assert finished, "the hold's second half (the trial's finish, the recording's save) never ran"


def test_a_journal_that_raises_does_not_end_the_watchdog(monkeypatch, tmp_path):
    go, s, live = _left(tmp_path)
    passes: list = []
    monkeypatch.setattr(live.jobs, "placed_open", lambda: (passes.append(1), _raises()))
    realhold.watch(live)
    realhold.watch(live)
    assert len(passes) == 2


@pytest.mark.parametrize("power", ["on", "off"])
@pytest.mark.parametrize("park", [False, True])
def test_the_watchdogs_own_pass_ends_a_job_that_left_with_no_hold(tmp_path, power, park):
    """`off`: a power release, and a park's own, take the drives off with the Go."""
    go, s, live = _left(tmp_path, park=park)
    s.host.power = power
    realhold.watch(live)
    record = live.jobs.record(job_id(go))
    assert (record["status"], record["evidence"][-1].get("judged")) == ("ended", "watchdog")


def test_a_job_the_watchdog_ends_short_of_its_target_is_never_done(tmp_path):
    go, s, live = _left(tmp_path)
    away = np.array(TARGET) - [0, 0, 5.0, 0, 0, 0]
    s.host.measured = lambda: away
    realhold.watch(live)
    record = live.jobs.record(job_id(go))
    assert (record["outcome"], record["evidence"][-1]["pose"]) == ("short", away.tolist())


def test_a_move_the_products_own_install_refuses_is_not_sent_and_names_its_job(monkeypatch, tmp_path):
    live, told = mover(monkeypatch, tmp_path, None)
    del live.drive  # (the stand-in `mover` set: RealLive's own drive from here)
    save = live.jobs.intent

    def then_the_lease_moves(*a, **k):
        job = save(*a, **k)
        live.lease.holder = 9
        return job

    monkeypatch.setattr(live.jobs, "intent", then_the_lease_moves)
    live.run_command(1, {"type": "move", "target": [0, 0, 33.5, 0, 0, 0], "speed": 0.5})
    (refused,) = [m for m in told if m["type"] == "refused"]
    record = live.jobs.record(refused["job"])
    assert record["status"] == "not_sent" and "lease moved on" in record["reason"]


def test_a_park_has_its_intent_and_its_reply_names_the_job(monkeypatch, tmp_path):
    live, told = mover(monkeypatch, tmp_path, lambda page, mode, *a, **k: live.jobs.placed(mode, live.session))
    realmove.start(live, 1, {"type": "park", "target": [0, 0, 33.5, 0, 0, 0], "speed": 0.5}, park=True)
    (planned,) = [m for m in told if m["type"] == "planned"]
    (row,) = calhist.read_log(tmp_path / "jobs.jsonl")
    assert (row["job"], row["event"], row["park"]) == (planned["job"], "intent", True)


def test_a_row_is_in_the_file_before_the_disk_is_told_to_sync(monkeypatch, tmp_path):
    path, fsync, synced = tmp_path / "jobs.jsonl", calhist.os.fsync, []
    monkeypatch.setattr(calhist.os, "fsync", lambda fd: (synced.append(path.read_text()), fsync(fd)))
    go = intent(jobs.Journal(path))
    assert job_id(go) in synced[0], "synced before the row left the buffer: a power cut loses it"


def test_the_digest_tells_two_moves_apart_and_the_same_one_alike(monkeypatch, tmp_path):
    live, _ = mover(monkeypatch, tmp_path, lambda page, mode, *a, **k: live.jobs.placed(mode, live.session))
    for z in (33.5, 34.5, 33.5):
        move(live, z)
    a, b, again = [r["digest"] for r in calhist.read_log(tmp_path / "jobs.jsonl")]
    assert a and a == again and a != b
