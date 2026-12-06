"""source/arrays.py: arrays built once per machine and input, mapped read-only by every process. A set is built once (a second ask maps
it: build is not called), handed out read-only and equal to what build made; its name moves with the inputs (bytes, dtype, shape) and
the code; a set that does not load is built again; where the code is unknown the arrays are built in memory, read-only, and nothing is
written. Drift's trees (space/drift.py _trees) are nbtree.pack's, mapped. Broken variants: a name without the inputs' shape maps one
set for two reshapes of the same bytes; a writable mapping lets a kernel change every process's trees."""

from __future__ import annotations

import errno
import fcntl
import os
import threading
import time

import numpy as np
import pytest

from source import arrays


@pytest.fixture
def cache(tmp_path, monkeypatch):
    monkeypatch.setenv("SP2_ARRAY_CACHE", str(tmp_path / "arrays"))
    return tmp_path / "arrays"


OWNER = arrays.__file__


def _counted(*out):
    calls = []

    def build():
        calls.append(1)
        return out

    return build, calls


def test_a_set_is_built_once_and_mapped_read_only(cache):
    a, b, empty = np.arange(12.0).reshape(3, 4), np.array([3, 1, 2], np.int64), np.zeros((0, 3))
    build, calls = _counted(a, b, empty)
    first = arrays.shared("t", OWNER, [a], build)
    again = arrays.shared("t", OWNER, [a], build)
    assert len(calls) == 1, "the second ask maps the set"
    assert isinstance(again[0].base, np.memmap), "mapped from the file"
    for got in (first, again):
        assert [x.dtype for x in got] == [a.dtype, b.dtype, empty.dtype]
        assert all(np.array_equal(x, y) for x, y in zip(got, (a, b, empty), strict=True)) and got[2].shape == (0, 3)
        assert not any(x.flags.writeable for x in got)
    with pytest.raises(ValueError, match="read-only"):
        again[0][0, 0] = 1.0


def test_the_name_moves_with_the_inputs_and_the_code(cache, monkeypatch):
    a = np.arange(6.0)
    names = {arrays.name("t", OWNER, [a]), arrays.name("t", OWNER, [a.reshape(2, 3)]), arrays.name("t", OWNER, [a.astype(np.float32)]), arrays.name("t", OWNER, [a + 1]), arrays.name("u", OWNER, [a])}
    assert len(names) == 5
    monkeypatch.setattr(arrays, "source_key", lambda owner: "another")
    assert arrays.name("t", OWNER, [a]) not in names


def test_zero_size_and_zero_d_inputs_are_named_by_their_shape(cache):
    names = {arrays.name("t", OWNER, [x]) for x in (np.zeros((0, 3)), np.zeros((0, 4)), np.array(5.0), np.array([5.0]))}
    assert len(names) == 4
    got = arrays.shared("t", OWNER, [np.array(5.0)], lambda: (np.array(5.0), np.zeros((0, 3))))
    assert got[0].shape == () and got[1].shape == (0, 3) and isinstance(got[1].base, np.memmap)


def test_a_set_that_cannot_be_saved_is_built_in_memory_and_a_failed_rename_flush_keeps_it(cache, monkeypatch):
    def full(*_):
        raise OSError(28, "No space left on device")

    a = np.arange(3.0)
    with monkeypatch.context() as m:
        m.setattr(arrays, "_synced", full)
        got = arrays.shared("t", OWNER, [a], lambda: (a.copy(),))
    assert np.array_equal(got[0], a) and not got[0].flags.writeable and not any(d.is_dir() for d in cache.glob("t-*"))
    assert not list(cache.glob(".tmp-*")), "nothing half written is left"
    real = arrays._durable
    monkeypatch.setattr(arrays, "_durable", lambda d: full() if d == cache else real(d))  # the rename's own flush fails
    got = arrays.shared("t", OWNER, [a], lambda: (a.copy(),))
    assert isinstance(got[0].base, np.memmap), "the set is whole and in place: mapped"


def test_freezing_leaves_the_builders_own_array_writable(cache, monkeypatch):
    monkeypatch.setattr(arrays, "source_key", lambda owner: None)
    mine = np.arange(3.0)
    got = arrays.shared("t", OWNER, [mine], lambda: (mine,))
    assert not got[0].flags.writeable and mine.flags.writeable


def test_a_file_system_without_locks_builds_in_memory(cache, monkeypatch):
    def nolock(*_):
        raise OSError(errno.ENOLCK, "No locks available")

    monkeypatch.setattr(arrays.fcntl, "flock", nolock)
    build, calls = _counted(np.ones(3))
    got = arrays.shared("t", OWNER, [np.ones(3)], build)
    assert len(calls) == 1 and not got[0].flags.writeable and not any(d.is_dir() for d in cache.glob("t-*"))


@pytest.mark.skipif(not hasattr(fcntl, "F_FULLFSYNC"), reason="F_FULLFSYNC: macOS")
def test_a_flush_goes_to_the_medium_falls_back_only_where_refused_and_a_device_error_keeps_nothing(cache, monkeypatch):
    calls, fsyncs, real = [], [], fcntl.fcntl

    def fake(err):
        def f(fd, cmd, *a):
            if cmd == fcntl.F_FULLFSYNC:
                calls.append(fd)
                if err:
                    raise OSError(err, os.strerror(err))
            return real(fd, cmd, *a)

        return f

    monkeypatch.setattr(arrays.os, "fsync", lambda fd: fsyncs.append(fd))
    a = np.arange(3.0)
    monkeypatch.setattr(arrays.fcntl, "fcntl", fake(None))
    arrays.shared("t", OWNER, [a], lambda: (a.copy(),))
    assert len(calls) == 4 and not fsyncs, "each .npy, count, the set and its parent: to the medium"
    monkeypatch.setattr(arrays.fcntl, "fcntl", fake(errno.ENOTTY))
    arrays.shared("t", OWNER, [a + 1], lambda: (a + 1,))
    assert fsyncs, "a file system that refuses F_FULLFSYNC: fsync"
    monkeypatch.setattr(arrays.fcntl, "fcntl", fake(errno.EIO))
    got = arrays.shared("t", OWNER, [a + 2], lambda: (a + 2,))
    assert not isinstance(got[0].base, np.memmap) and not got[0].flags.writeable, "a device error: built in memory"
    assert not any(d.is_dir() for d in cache.glob(".tmp-*")) and arrays.name("t", OWNER, [a + 2]) not in {d.name for d in cache.iterdir()}


@pytest.mark.skipif(os.geteuid() == 0, reason="root writes through mode 0o500")
def test_a_cache_that_cannot_be_written_builds_in_memory(tmp_path, monkeypatch):
    locked = tmp_path / "locked"
    locked.mkdir()
    locked.chmod(0o500)
    try:
        monkeypatch.setenv("SP2_ARRAY_CACHE", str(locked / "arrays"))
        build, calls = _counted(np.ones(3))
        got = arrays.shared("t", OWNER, [np.ones(3)], build)
        assert len(calls) == 1 and np.array_equal(got[0], np.ones(3)) and not got[0].flags.writeable
    finally:
        locked.chmod(0o700)


def test_unknown_code_builds_in_memory_and_writes_nothing(cache, monkeypatch):
    monkeypatch.setattr(arrays, "source_key", lambda owner: None)
    build, calls = _counted(np.ones(3))
    got = arrays.shared("t", OWNER, [np.ones(3)], build)
    assert len(calls) == 1 and not got[0].flags.writeable and not cache.exists()


def test_a_set_that_does_not_load_is_built_again(cache):
    a = np.arange(4.0)
    arrays.shared("t", OWNER, [a], lambda: (a,))
    (cache / arrays.name("t", OWNER, [a]) / "0.npy").write_bytes(b"not an array")
    build, calls = _counted(a)
    assert np.array_equal(arrays.shared("t", OWNER, [a], build)[0], a) and len(calls) == 1


def test_askers_at_once_build_once(cache):  # (threads: flock is per open file, so each asker's lock is its own as a process's)
    a = np.arange(5.0)
    calls, out = [], []

    def build():
        calls.append(1)
        time.sleep(0.2)
        return (a,)

    ts = [threading.Thread(target=lambda: out.append(arrays.shared("t", OWNER, [a], build))) for _ in range(4)]
    for t in ts:
        t.start()
    for t in ts:
        t.join()
    assert len(calls) == 1 and len(out) == 4


def test_gc_drops_sets_not_mapped_and_old_temporaries_and_keeps_the_rest(cache):
    a, b = np.arange(3.0), np.arange(4.0)
    arrays.shared("t", OWNER, [a], lambda: (a,))
    arrays.shared("t", OWNER, [b], lambda: (b,))
    old, kept = cache / arrays.name("t", OWNER, [a]), cache / arrays.name("t", OWNER, [b])
    stale, fresh = cache / ".tmp-killed", cache / ".tmp-building"
    stale.mkdir()
    fresh.mkdir()
    long_ago = time.time() - 3 * 86400
    for d in (old, stale):
        os.utime(d, (long_ago, long_ago))
    assert arrays.gc(1.0) == 1
    assert not old.exists() and not stale.exists() and kept.exists() and fresh.exists()


def test_drifts_trees_are_nbtree_pack_mapped_and_named_by_drifts_closure(cache, monkeypatch):
    from space import drift, nbtree
    from space.drift import _trees

    owners, key = [], arrays.source_key
    monkeypatch.setattr(arrays, "source_key", lambda owner: owners.append(owner) or key(owner))

    rng = np.random.default_rng(0)
    meshes = [(rng.normal(size=(8, 3)), rng.integers(0, 8, size=(10, 3)).astype(np.int64)) for _ in range(3)]
    want = nbtree.pack([nbtree.build(V, F) for V, F in meshes])
    for _ in range(2):  # built, then mapped
        got = _trees("drift-trees", meshes)
        assert len(got) == len(want) and all(np.array_equal(x, y) and x.dtype == y.dtype for x, y in zip(got, want, strict=True))
        assert not any(x.flags.writeable for x in got)
    assert len(list(cache.glob("drift-trees-*/"))) == 1
    assert set(owners) == {drift.__file__}, "the recipe's module: its closure holds nbtree, source/arrays.py and the recipe"
