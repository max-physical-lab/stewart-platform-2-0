"""The offline replay's pure parts (host/shadow/replay.py): the records grouped by link time, and the G474
clock minus the host's from the STATUS records (the G474's ClockModel fed the arrival times). The replay of a real raw log through the shadow is
the emu test (not in the tree), which waits for the j8 assets."""

import json
from pathlib import Path

import pytest

from host.clock.model import ClockModel
from host.link.fwcfg import const
from host.shadow import events as ev
from host.shadow import replay
from host.link.linklog import DOWN, UP

FRAMES = json.loads((Path(__file__).resolve().parent / "fixtures/wire_frames.json").read_text())["frames"]
UPWARD = {"reply", "status", "health"}


def records(frames, t0=1.0, step=1e-3):
    return [(t0 + k * step, UP if f["fields"]["type"] in UPWARD else DOWN, bytes.fromhex(f["hex"])) for k, f in enumerate(frames)]


def test_the_event_log_names_its_raw_segments_and_nothing_is_refused(tmp_path):
    (tmp_path / "link-1.jsonl").write_text("")
    (tmp_path / "link-1.jsonl.raw.0").write_bytes(b"")
    assert replay.raw_base(str(tmp_path / "link-1.jsonl")) == str(tmp_path / "link-1.jsonl.raw")
    assert replay.raw_base(str(tmp_path / "link-1.jsonl.raw")) == str(tmp_path / "link-1.jsonl.raw")
    with pytest.raises(SystemExit, match="no raw segments"):
        replay.raw_base(str(tmp_path / "link-2.jsonl"))


def test_chunks_group_by_link_time_and_keep_order():
    recs = [(0.0, 0, b"a"), (0.01, 0, b"b"), (0.049, 0, b"c"), (0.05, 0, b"d"), (0.12, 0, b"e")]
    groups = replay.chunks(recs, 0.05)
    assert [[r[2] for r in g] for g in groups] == [[b"a", b"b", b"c"], [b"d"], [b"e"]]
    assert replay.chunks([], 0.05) == []


def test_chunks_of_the_golden_frames_cover_every_record_once():
    recs = records(FRAMES, step=0.01)
    groups = replay.chunks(recs, 0.05)
    assert sum(len(g) for g in groups) == len(recs)
    assert [r for g in groups for r in g] == recs


def test_theta_track_is_the_clock_model_over_the_statuses_by_arrival_time():
    recs = records(FRAMES)
    track = replay.theta_track(recs)
    statuses = [e for e in ev.Events().feed(recs) if isinstance(e, ev.Status)]
    assert len(track) == len(statuses) > 0
    cs = ClockModel(const("RISE"), const("PLAY_REBASE"))
    for (t, theta), st in zip(track, statuses, strict=True):
        cs.sample(st.t_rx, st.now, st.off)
        assert t == st.t_rx and theta == cs.theta


def test_theta_at_holds_the_last_status_at_or_before_the_time():
    track = [(1.0, 0.5), (2.0, 0.6), (3.0, 0.7)]
    assert replay._theta_at(track, 0, 0.5) == (0, 0.0)  # before the first status: 0
    assert replay._theta_at(track, 0, 2.5) == (2, 0.6)
    assert replay._theta_at(track, 2, 9.0) == (3, 0.7)
