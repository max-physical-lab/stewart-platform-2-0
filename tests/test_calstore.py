"""The calibration store (host/cal/calstore.py, host/cal/calhist.py): one writer, read-modify-write, a rev and a snapshot for every change."""

import errno
import gzip
import json
import multiprocessing
import os
import subprocess
import sys
import time
from dataclasses import replace

import pytest

from host.cal import calhist, calib, calstore
from host.link import calmodel
from host.cal.calrules import HOST_KEYS, STORE_KEYS
from host.cal.calstore import CalStore, Conflict, ForeignWrite
from host.cal.calfile import CalFile, Outcome
from tests.calfixtures import seed_cal

GOOD = {
    "version": 1,
    "legmap": [2, 1, 3, 4, 5, 6],
    "sign": [1, -1, 1, -1, 1, -1],
    "turns": [0, 1, -2, 0, 0, 3],
    "zero": [0.01, -0.02, 0.0, 0.003, 0.0, -0.1],
    "current_ma": [1000] * 6,
    "meta": {"by": "test"},
}
FELIX = {
    k: GOOD[k] for k in ("version", "legmap", "sign", "turns", "zero", "current_ma", "meta")
}  # (the flat shape felix has today)


def store(path, **kw):
    return CalStore(path, fullsync=False, **kw)


def written(tmp_path, name="c.json"):
    """A file the store wrote once (rev 1), and the Calib that wrote it, as loaded."""
    path = tmp_path / name
    seed_cal(calmodel.validate(GOOD), path)
    return path, calib.load(path)


def bringup_file(path):
    f = CalFile(path, "real")
    steps = {
        "can": {"can": {"addresses": [1, 2, 3, 4, 5, 6]}},
        "h5": {"h5": {"ok": True}},
        "legmap": {
            "leg_map": {
                "leg_of_address": [1, 0, 2, 3, 4, 5],
                "sign_of_address": [1, -1, 1, -1, 1, -1],
                "confirmed": True,
            }
        },
        "homing": {"homing": {"turns": [0, 1, -2, 0, 0, 3]}},
        "zero": {
            "vision_zero": {"stills": 2},
            "zero": [0.01, -0.02, 0.0, 0.003, 0.0, -0.1],
            "zero_cov": [[0.0] * 6] * 6,
        },
        "servo": {"servo": {"kp": 1}},
        "latency": {"latency": {"ms": 3}},
        "camera": {"camera": {"fx": 1}},
        "ball": {"ball": {"golf": {}}},
        "rally": {"rally": {"n": 1}},
        "validate": {"validation": {"pass": True}},
    }
    for step, sections in steps.items():
        f.record(step, Outcome(sections=sections), "test")
    return f


def test_host_save_keeps_every_bringup_section(tmp_path):
    path = tmp_path / "calibration.json"
    bringup_file(path)
    before = json.loads(path.read_text())
    assert {
        "can",
        "h5",
        "leg_map",
        "homing",
        "vision_zero",
        "zero_cov",
        "servo",
        "latency",
        "camera",
        "ball",
        "rally",
        "validation",
        "steps",
        "seq",
    } <= set(before)
    c = calib.load(path)
    seed_cal(replace(c, turns=(1, 1, -2, 0, 0, 3)), path)
    after = json.loads(path.read_text())
    assert (
        after["turns"] == [1, 1, -2, 0, 0, 3] and after["rev"] == before["rev"] + 1
    )  # (one rev for each bring-up record, then the host's)
    skip = {*HOST_KEYS, *STORE_KEYS}
    assert calhist.canonical({k: v for k, v in before.items() if k not in skip}) == calhist.canonical(
        {k: v for k, v in after.items() if k not in skip}
    )


def test_actor_cannot_write_keys_it_does_not_own(tmp_path):
    path, _ = written(tmp_path)
    with pytest.raises(ValueError, match="host:trim"):
        store(path).update("host:trim", "x", lambda d: d.__setitem__("current_ma", [500] * 6))
    with pytest.raises(ValueError, match="unknown calibration actor"):
        store(path).update("nobody", "x", lambda d: None)
    assert calib.load(path).current_ma == (1000,) * 6


def test_guarded_conflict_names_the_writer(tmp_path):
    path, c = written(tmp_path)
    assert c.rev == 1
    store(path).update("host:trim", "other", lambda d: d.__setitem__("zero", [0.02] * 6))  # rev 2
    with pytest.raises(Conflict, match="host:trim") as e:
        calib.write_host(replace(c, zero=(0.0,) * 6), ("zero",), "host:rezero", "mine", path)
    assert (e.value.kind, e.value.have_rev, e.value.want_rev, e.value.by) == ("rev", 2, 1, "host:trim")
    got = calib.write_host(
        replace(c, current_ma=(900,) * 6), ("current_ma",), "host:current", "mine", path
    )  # (current_ma was not touched)
    assert got.rev == 3 and calib.load(path).zero == (0.02,) * 6 and calib.load(path).current_ma == (900,) * 6


def test_history_has_one_snapshot_per_rev_and_rev0_adopts_a_legacy_file(tmp_path):
    path = tmp_path / "c.json"
    path.write_text(json.dumps(FELIX))
    original = path.read_bytes()
    c = calib.load(path)
    assert c.rev == 0
    calib.write_host(replace(c, zero=(0.05,) * 6), ("zero",), "host:trim", "trim", path)
    s = store(path)
    h = s.history()
    assert [(e.rev, e.actor) for e in h] == [(0, "adopt"), (1, "host:trim")]
    assert gzip.decompress(h[0].file.read_bytes()) == original and s.snapshot(0) == FELIX
    assert h[1].keys == ("zero",) and h[1].sha256 == calstore.sha(path)
    assert s.diff(0, 1).keys() >= {"zero", "rev", "write", "host_writes"}


def test_restore_writes_a_new_rev(tmp_path):
    path, c = written(tmp_path)
    s = store(path)
    s.update("host:trim", "t", lambda d: d.__setitem__("zero", [0.02] * 6))
    s.update("host:current", "c", lambda d: d.__setitem__("current_ma", [800] * 6))
    assert s.rev() == 3
    doc = s.restore(1, "cal:restore", "back", expect_rev=3)  # rev 3 was read
    assert doc["rev"] == 4 and {k: v for k, v in doc.items() if k not in STORE_KEYS} == {
        k: v for k, v in s.snapshot(1).items() if k not in STORE_KEYS
    }
    s.begin("rezero", "host:rezero", {"legs": [0]}, expect_rev=4)
    with pytest.raises(Conflict) as e:
        s.restore(1, "cal:restore", "again", expect_rev=5)  # rev 5 (the begin's) was read: the journal refuses
    assert e.value.kind == "journal"


def test_journal_begin_next_round_commit_and_abort(tmp_path):
    path, _ = written(tmp_path)
    s = store(path)
    p = s.begin(
        "rezero",
        "host:rezero",
        {"legs": [0], "k_of": {"0": 1}, "want": [0.0] * 6, "new": {"turns": [1]}},
        expect_rev=1,
        op_id="abc",
    )["pending"]
    assert (p["id"], p["round"], p["state"], p["base_rev"]) == ("abc", 1, "begun", 1)
    p2 = s.begin("rezero", "host:rezero", {"k_of": {"0": 2}, "new": {"turns": [2]}}, expect_rev=1, op_id="abc")[
        "pending"
    ]
    assert p2["round"] == 2 and p2["k_of"] == {"0": 2} and p2["legs"] == [0]
    with pytest.raises(Conflict) as e:
        s.begin("rezero", "host:rezero", {}, expect_rev=1, op_id="zzz")
    assert e.value.kind == "journal"
    done = s.commit("abc", "host:rezero", lambda d: d.__setitem__("turns", [9, 1, -2, 0, 0, 3]), "rezero")
    assert "pending" not in done and done["turns"][0] == 9 and done["host_writes"]["turns"]["actor"] == "host:rezero"
    s.begin("rezero", "host:rezero", {}, expect_rev=done["rev"], op_id="def")
    assert s.abort("def", "host:rezero", "no", False)["last_abort"]["rolled_back"] is False
    with pytest.raises(Conflict):
        s.commit("def", "host:rezero", lambda d: None, "x")


def _bump(path, n):
    s = CalStore(path, fullsync=False)
    for _ in range(n):
        while True:
            try:
                s.update(
                    "host:current",
                    "bump",
                    lambda d: d.__setitem__("current_ma", [d["current_ma"][0] + 1, *d["current_ma"][1:]]),
                    expect_rev=s.rev(),
                    guard=("current_ma",),
                )
                break
            except Conflict as e:
                if e.kind != "rev":
                    raise


def test_flock_serialises_two_writers(tmp_path):
    path = tmp_path / "c.json"
    path.write_text(json.dumps({**FELIX, "rev": 0}))
    ctx = multiprocessing.get_context("spawn")
    procs = [ctx.Process(target=_bump, args=(path, 50)) for _ in range(2)]
    for p in procs:
        p.start()
    for p in procs:
        p.join(120)
        assert p.exitcode == 0
    s = store(path)
    doc = s.read()
    assert doc["rev"] == 100 and doc["current_ma"][0] == 1100  # (no increment lost)
    assert (
        len(s.history()) == 100 and len((path.with_name("c.history") / "index.jsonl").read_text().splitlines()) == 100
    )


@pytest.mark.parametrize("call", ["ftruncate", "write"])
def test_a_lock_with_no_room_for_its_tag_keeps_a_second_writer_out(tmp_path, monkeypatch, call):
    def no_room(*a):
        raise OSError(errno.ENOSPC, "No space left on device")

    monkeypatch.setattr(calhist.os, call, no_room)
    lock = tmp_path / "c.lock"
    with calhist.flock(lock, 0.0, "first"):
        with pytest.raises(calhist.LockBusy), calhist.flock(lock, 0.0, "second"):
            pass
    with calhist.flock(lock, 0.0, "third"):
        pass


def test_crash_between_snapshot_and_replace_leaves_old_live_file(tmp_path, monkeypatch):
    path, c = written(tmp_path)
    s = store(path)
    s.update("host:trim", "t", lambda d: d.__setitem__("zero", [0.02] * 6))
    before = path.read_bytes()

    real_replace = calstore.os.replace

    def boom(src, dst, *a, **k):  # (the snapshot's own replace goes through; only the live file's fails)
        if os.fspath(dst) == str(path):
            raise OSError("power")
        return real_replace(src, dst, *a, **k)

    monkeypatch.setattr(calstore.os, "replace", boom)
    with pytest.raises(OSError):
        s.update("host:trim", "t", lambda d: d.__setitem__("zero", [0.03] * 6))
    monkeypatch.undo()
    assert path.read_bytes() == before and not [p for p in tmp_path.iterdir() if p.name.endswith(".tmp")]
    assert list(tmp_path.glob("c.history/000003-*"))  # (the orphan is on disk ...)
    assert [e.rev for e in s.history()] == [1, 2]  # (... and not in the history)
    s.update("host:trim", "t", lambda d: d.__setitem__("zero", [0.04] * 6))
    assert [e.rev for e in s.history()] == [1, 2, 3] and len(
        list(tmp_path.glob("c.history/000003-*"))
    ) == 1  # (the retry replaced it)


def test_foreign_write_detected(tmp_path):
    path, c = written(tmp_path)
    s = store(path)
    s.update("host:trim", "t", lambda d: d.__setitem__("zero", [0.02] * 6))
    s.update("host:trim", "t", lambda d: d.__setitem__("zero", [0.03] * 6))
    path.write_text(json.dumps({**FELIX, "zero": [0.5, 0, 0, 0, 0, 0]}))  # (an old program saving its 7 keys)
    with pytest.raises(ForeignWrite, match="adopt"):
        s.update("host:trim", "t", lambda d: d.__setitem__("zero", [0.04] * 6))


def test_write_host_creates_file_when_absent(tmp_path):
    path = tmp_path / "sub" / "c.json"
    c = calmodel.validate(GOOD)
    got = calib.write_host(c, ("zero",), "host:trim", "first", path)
    doc = json.loads(path.read_text())
    assert got.rev == 1 and doc["version"] == 1 and doc["meta"] == {"by": "test"} and all(k in doc for k in HOST_KEYS)
    assert calib.load(path) == c
    with pytest.raises(calmodel.CalibrationError, match="no calibration"):
        store(tmp_path / "other.json").update("host:trim", "x", lambda d: None)


def test_unloaded_calib_writes_unguarded_but_logged(tmp_path):
    path, c = written(tmp_path)
    store(path).update("host:trim", "other", lambda d: d.__setitem__("zero", [0.02] * 6))
    unloaded = calmodel.validate(GOOD)
    assert unloaded.rev is None
    got = calib.write_host(replace(unloaded, zero=(0.07,) * 6), ("zero",), "host:trim", "from code", path)
    w = store(path).read()["write"]
    assert got.rev == 3 and (w["actor"], w["reason"], w["keys"]) == ("host:trim", "from code", ["zero"])


@pytest.mark.timing  # a latency claim: a held lock is refused at its own timeout, not waited on (a speed; oscar's clock)
def test_lock_timeout_raises_locked_fast(tmp_path):
    path, _ = written(tmp_path)
    lock_timeout = 0.05
    s = store(path, lock_timeout=lock_timeout)
    holder = subprocess.Popen(
        [
            sys.executable,
            "-c",
            "import fcntl,os,sys\nfd=os.open(sys.argv[1],os.O_RDWR)\nfcntl.flock(fd,fcntl.LOCK_EX)\nprint('held',flush=True)\nsys.stdin.read()",
            str(s.lock_path),
        ],
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        text=True,
    )
    try:
        assert holder.stdout is not None and holder.stdout.readline().strip() == "held"  # (another process holds it)
        t = time.monotonic()
        with pytest.raises(Conflict) as e:
            s.update("host:trim", "t", lambda d: None)
        assert (
            e.value.kind == "locked" and time.monotonic() - t < 10 * lock_timeout
        )  # refused after its own timeout, with a 10x margin
    finally:
        holder.communicate()  # (stdin closed: it exits and the lock is free)
    s.update("host:trim", "t", lambda d: None)  # (and it works again once the lock is free)


def test_an_older_copy_put_back_is_foreign_not_a_rewrite_of_history(tmp_path):
    path, _ = written(tmp_path)
    s = store(path)
    old = path.read_bytes()  # rev 1
    for z in (0.02, 0.03):
        s.update("host:trim", "t", lambda d, z=z: d.__setitem__("zero", [z] * 6))
    path.write_bytes(old)  # an operator copies the rev-1 backup back
    snaps = sorted(p.name for p in s.history_dir.glob("*.json.gz"))
    with pytest.raises(ForeignWrite) as e:
        s.update("host:trim", "t", lambda d: d.__setitem__("zero", [0.04] * 6))
    assert (
        e.value.kind == "foreign" and sorted(p.name for p in s.history_dir.glob("*.json.gz")) == snaps
    )  # (no snapshot was destroyed)


def test_restamp_changes_geom_and_other_actors_cannot(tmp_path):
    path, _ = written(tmp_path)
    store(path, geom={"v": 1}).update("host:trim", "t", lambda d: d.__setitem__("zero", [0.02] * 6))
    assert s_geom(path) == {"v": 1}
    got = store(path, geom={"v": 2}).update("cal:restamp", "re", lambda d: None)
    assert got["geom"] == {"v": 2} and got["write"]["keys"] == ["geom"]
    got = store(path).update("cal:restamp", "re", lambda d: d.__setitem__("geom", {"v": 3}))
    assert got["geom"] == {"v": 3}
    with pytest.raises(ValueError):
        store(path).update("host:trim", "t", lambda d: d.__setitem__("geom", {"v": 4}))


def s_geom(path):
    return json.loads(path.read_text())["geom"]


def test_read_and_construct_create_nothing(tmp_path):
    s = CalStore(tmp_path / "c.json")
    assert s.read() == {} and s.rev() == 0 and s.history() == [] and list(tmp_path.iterdir()) == []
    path = tmp_path / "d.json"
    path.write_text(json.dumps(FELIX))
    d = CalStore(path)
    d.read()
    d.rev()
    d.history()
    assert [p.name for p in tmp_path.iterdir()] == ["d.json"]


def test_sha_matches_both_legacy_implementations(tmp_path):
    import hashlib

    path, _ = written(tmp_path)
    assert calstore.sha(path) == hashlib.sha256(path.read_bytes()).hexdigest()
    assert calstore.sha(tmp_path / "none.json") is None


def test_old_validate_loads_a_store_written_file(tmp_path):
    path, c = written(tmp_path)
    raw = json.loads(path.read_text())
    assert {"rev", "write", "host_writes"} <= set(raw)
    assert calmodel.validate(raw) == c and calmodel.validate(raw).rev == 1 and calib.load(path).rev == 1
