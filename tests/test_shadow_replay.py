"""The offline replay's pure parts (host/shadow/replay.py): the records grouped by link time, and the G474
clock minus the host's from the STATUS records (the G474's ClockModel fed the arrival times). The replay of a real raw log through the shadow is
the emu test (not in the tree), which waits for the j8 assets."""

import gzip
import json
from pathlib import Path

import pytest

from host.cal import calhist
from host.cal.calstore import CalStore
from host.clock.model import ClockModel
from host.base.fwcfg import const
from host.shadow import events as ev
from host.shadow import replay
from host.base.eventlog import DOWN, UP
from host.tapes import pins
from tests.calfixtures import GOOD, write_cal_file

FRAMES = json.loads((Path(__file__).resolve().parent / "fixtures/wire_frames.json").read_text())["frames"]
UPWARD = {"reply", "status", "health"}


def records(frames, t0=1.0, step=1e-3):
    return [
        (t0 + k * step, UP if f["fields"]["type"] in UPWARD else DOWN, bytes.fromhex(f["hex"]))
        for k, f in enumerate(frames)
    ]


def test_the_event_log_names_its_raw_segments_and_nothing_is_refused(tmp_path):
    (tmp_path / "link-1.jsonl").write_text("")
    (tmp_path / "link-1.jsonl.raw.0").write_bytes(b"")
    assert replay.raw_base(str(tmp_path / "link-1.jsonl")) == str(tmp_path / "link-1.jsonl.raw")
    assert replay.raw_base(str(tmp_path / "link-1.jsonl.raw")) == str(tmp_path / "link-1.jsonl.raw")
    with pytest.raises(SystemExit, match="no raw segments"):
        replay.raw_base(str(tmp_path / "link-2.jsonl"))


def test_chunks_group_by_link_time_and_keep_order():
    recs = [(0.0, 0, b"a"), (0.01, 0, b"b"), (0.049, 0, b"c"), (0.05, 0, b"d"), (0.12, 0, b"e")]
    groups = list(replay.chunks(recs, 0.05))
    assert [[r[2] for r in g] for g in groups] == [[b"a", b"b", b"c"], [b"d"], [b"e"]]
    assert list(replay.chunks([], 0.05)) == []


def test_chunks_of_the_golden_frames_cover_every_record_once():
    recs = records(FRAMES, step=0.01)
    groups = list(replay.chunks(recs, 0.05))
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


def test_a_catalog_id_is_a_log_under_the_state_dir_and_its_head_is_read(tmp_path, monkeypatch):
    """bench/catalog.py's `rel` replays as it is, from any folder (#1048)."""
    state, elsewhere = tmp_path / "state", tmp_path / "cwd"
    (state / "links").mkdir(parents=True)
    elsewhere.mkdir()
    monkeypatch.setenv("SP2_STATE_DIR", str(state))
    monkeypatch.chdir(elsewhere)
    log = state / "links" / "link-20261214-000542.jsonl"
    log.write_text(
        '{"t": 0.0, "kind": "session", "rig_sha": "ab"}\nnot json\n{"t": 0.2, "kind": "calibration", "rev": 7}\n'
    )
    (state / "links" / "link-20261214-000542.jsonl.raw.0.gz").write_bytes(gzip.compress(b""))
    base = replay.raw_base("links/link-20261214-000542.jsonl")
    assert base == f"{log}.raw"
    assert [e["kind"] for e in replay.events_of(base)] == ["session", "calibration"]


def test_the_log_is_read_with_every_calibration_rev_it_names_however_late(tmp_path, monkeypatch):
    path = write_cal_file(tmp_path, monkeypatch)  # rev 1
    CalStore(path).update("host:save", "later", lambda d: d.update(zero=[0.1] * 6))  # rev 2
    log = tmp_path / "link-1.jsonl"
    lines = [
        {"t": 0.1, "kind": "calibration", "rev": 1},
        *({"t": 1.0, "kind": "health"},) * replay.LOG_HEAD,
        {"t": 9.5, "kind": "calibration", "rev": 2},
    ]
    log.write_text("".join(json.dumps(e) + "\n" for e in lines))
    zero, later, said = replay.calibration_of(replay.events_of(f"{log}.raw"), None)
    assert zero.tolist() == GOOD["zero"] and said == {"rev": 1, "switched": [2]}
    assert [(t, z.tolist()) for t, z in later] == [(9.5, [0.1] * 6)]
    with pytest.raises(SystemExit, match="rev 9 is not in this machine's history"):
        replay.calibration_of([{"kind": "calibration", "rev": 9}], None)
    with pytest.raises(SystemExit, match="names no calibration rev"):
        replay.calibration_of([], None)
    assert replay.calibration_of([], str(path))[1:] == ([], {"file": str(path)})


def test_a_later_calibration_is_switched_to_on_the_raw_records_clock(tmp_path, monkeypatch):
    """The daemon's raw records are on its own link time, which starts after the hub's: a switch at the event's own `t` came that much late."""
    CalStore(write_cal_file(tmp_path, monkeypatch)).update("host:save", "later", lambda d: d.update(zero=[0.1] * 6))
    log = tmp_path / "link-1.jsonl"
    clock = {"kind": "clock", "wall": 1.7e9, "mono": 1.0, "scale": 1.0}
    lines = [
        {"t": 0.1, "kind": "calibration", "rev": 1},
        {**clock, "t": 2.2, "link_t": 0.0, "segment": 0},
        *({"t": 3.0, "kind": "health"},) * replay.LOG_HEAD,
        {**clock, "t": 402.0, "link_t": 399.5, "segment": 1},
        {"t": 409.5, "kind": "calibration", "rev": 2},
        {**clock, "t": 802.0, "link_t": 799.0, "segment": 2},
    ]
    log.write_text("".join(json.dumps(e) + "\n" for e in lines))
    _, later, _ = replay.calibration_of(replay.events_of(f"{log}.raw"), None)
    assert [t for t, _ in later] == [pytest.approx(407.0)]


def test_the_log_is_read_with_the_rig_it_names_and_one_this_machine_lacks_is_refused(tmp_path, monkeypatch):
    served = b'{"legs": []}'
    sha = calhist.digest(served)
    monkeypatch.setattr(replay.pins, "here", lambda name, want: served if (name, want) == (pins.RIG, sha) else None)
    assert replay.rig_from([{"kind": "session", "rig_sha": sha}], None) == ({"legs": []}, {"sha": sha})
    with pytest.raises(SystemExit, match="is not the one served here"):
        replay.rig_from([{"kind": "session", "rig_sha": "0" * 64}], None)
    with pytest.raises(SystemExit, match="names no rig"):
        replay.rig_from([{"kind": "session"}], None)  # (a log from before the session event named it)
    given = tmp_path / "rig.json"
    given.write_bytes(served)
    assert replay.rig_from([], str(given)) == ({"legs": []}, {"file": str(given), "sha": sha})


def test_decoder_yields_before_reading_the_next_record():
    status = next(f for f in FRAMES if f["fields"]["type"] == "status")
    source = iter(records([status, status]))
    events = ev.Events().iter_events(source)
    assert isinstance(next(events), ev.Status)
    assert next(source)[0] == 1.001  # the second record is still with the caller
