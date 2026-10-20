"""A job held back for the starved head goes to the opportunistic tier (tools/cloud-batch-lib.sh start_pending). The r5 stall (10-21):
a 30-wide head waited on memory; every later job fitted the budget but was too long to backfill in front of the head, so each was held,
and none was offered to the opportunistic tier, which is outside the head's slots and memory: 161 queued, 8 of 40 slots busy.
8 vCPU / 20 GB box (lane share 17.1 GB). H (n=2 x 5 GB = 10 GB) runs; W (n=4 x 3 GB = 12 GB) fits only beside nothing: the head.
B (n=2 x 1 GB, 40 min) fits the budget beside H, but would keep W out longer than H's 30 min."""

from batch_driver import Batch, Run
from test_cloud_batch_opp import _opp, _started


def _box(tmp_path, avail):
    b = Batch(tmp_path)
    (b.tmp / "state" / "mem").write_text("20\n")
    b.cpu(1.0)
    b.mem_avail(avail)
    b.env["SP2_BATCH_OPP_RAMP_S"] = "0"
    b.add("x", 2, 30, "h", "out", "--mem", "5")
    b.add("x", 4, 5, "w", "out", "--mem", "3")
    return b, Run(b)


def _head_then_b(b, r):
    r.step()
    r.step(15)
    r.step(15)  # W has not fit for 2+ ticks: the head
    assert _started(b) == ["h"], b.starts()
    b.add("x", 2, 40, "b", "out", "--mem", "1")
    r.step(15)


def test_a_job_held_for_the_head_starts_opportunistically_when_the_box_has_room(tmp_path):
    b, r = _box(tmp_path, avail=18.0)
    _head_then_b(b, r)
    assert _started(b) == ["h", "b"] and _opp(b) == ["b"], b.lines()  # outside the head's books: W still starts when H ends
    r.finish("h")
    r.step(15)
    assert _started(b) == ["h", "b", "w"], b.starts()
    r.finish("b", "w")
    r.drain(dt=15)


def test_without_measured_room_it_still_waits_for_the_head(tmp_path):
    b, r = _box(tmp_path, avail=3.0)  # 17 GB used: no opportunistic room
    _head_then_b(b, r)
    assert _started(b) == ["h"] and _opp(b) == [], b.lines()
    r.finish("h")
    r.step(15)
    assert _started(b)[1] == "w", b.starts()  # the head first, then B
    r.drain(finishing=True)
