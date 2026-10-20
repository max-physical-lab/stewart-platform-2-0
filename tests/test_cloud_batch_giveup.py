"""A batch whose box is gone: cloud-up runs in the background (the status file keeps being written, so the stop guard still sees the batch),
and a box that cannot be had because today's budget is spent or the spot quota is full ends the run after SP2_BATCH_GIVEUP_MIN minutes
instead of waiting for ever. Driven on the fake clock (batch_driver.py): a "minute" is one fake second (SP2_BATCH_MIN_S=1)."""

import pytest
from batch_driver import Batch, Run

ENV = {"SP2_BATCH_CHECK_S": "0", "SP2_BATCH_RETRY_S": "1", "SP2_BATCH_MIN_S": "1", "SP2_BATCH_GIVEUP_MIN": "5"}


@pytest.mark.parametrize(("marker", "text"), [("budget", "budget is spent"), ("quota", "spot vCPU quota is full")])
def test_no_box_for_budget_or_quota_ends_the_run_and_leaves_the_jobs_queued(tmp_path, marker, text):
    b = Batch(tmp_path)
    b.add("a", 6, 40, "down:a")  # the box goes away under it
    b.add("b", 6, 30, "b")  # does not fit beside a (10 slots): it waits for a box
    r = Run(b, env=ENV)
    r.step()
    (b.state / marker).write_text("")  # cloud-up now refuses
    r.finish("down:a")
    for _ in range(4):
        assert r.step(1)  # not yet 5 "minutes"
    for _ in range(4):  # past them: it gives up within a tick or two (step is False once the run has ended)
        if not r.step(2):
            break
    assert not r.alive()
    out = r.out()
    assert r.p.returncode == 75 and "giving up" in out and text in out, out
    assert [s[0] for s in b.starts()] == ["j1"] and "j2" in b.sh("list").stdout  # b never ran, it is still queued
    assert b.ups()[-1] == "up --down"  # the end is still clean (summary, KPI, the box goes down)
    assert (b.run_dir() / "meta").exists()


def test_a_box_that_is_merely_down_is_waited_for_not_given_up_on(tmp_path):
    b = Batch(tmp_path)
    b.add("a", 6, 40, "downstay:a")  # a plain `up` cannot bring it back, but not for budget or quota
    b.add("b", 6, 30, "b")
    r = Run(b, env=ENV)
    r.step()
    r.finish("downstay:a")
    for _ in range(12):
        assert r.step(1)  # far past 5 "minutes": still waiting
    assert r.alive()
    r.terminate()


def test_the_status_file_keeps_being_written_while_a_box_starts(tmp_path):
    """cloud-up used to block the tick: a slow resume (minutes) left the status file stale and the stop guard blind to the batch."""
    b = Batch(tmp_path)
    b.add("a", 6, 40, "downstay:a")
    b.add("b", 6, 30, "b")
    r = Run(b, env=ENV | {"SP2_BATCH_UP_GRACE_S": "0"})  # do not wait for cloud-up at all inside a tick
    r.step()
    r.finish("downstay:a")
    t0 = int((b.run_dir() / "status").read_text().split("t=")[1])
    for _ in range(3):
        r.step(1)
    assert int((b.run_dir() / "status").read_text().split("t=")[1]) >= t0 + 3
    r.terminate()
