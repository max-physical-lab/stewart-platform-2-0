"""core/storepack.py: a packed offload file is the same record: its content hash, its reader and its location all still answer."""

from __future__ import annotations

import hashlib
import os
import struct
import time

import pytest

from core import storage, storepack
from host.link import linklog

REC = struct.Struct("<dBI")


def _segment(records: list[tuple[float, int, bytes]]) -> bytes:
    return b"".join(REC.pack(t, d, len(b)) + b for t, d, b in records)


def _old(path, days=30):
    t = time.time() - days * 86400
    os.utime(path, (t, t))


def test_a_packed_segment_reads_back_to_the_same_records_hash_and_location(tmp_path):
    state, offload = tmp_path / "state", tmp_path / "offload"
    (state / "links").mkdir(parents=True)
    (offload / "links").mkdir(parents=True)
    recs = [(float(i), i % 2, bytes([i]) * (50 + i)) for i in range(200)]
    data = _segment(recs)
    seg = offload / "links" / "link-1.jsonl.raw.0"
    seg.write_bytes(data)
    _old(seg)
    rel = "links/link-1.jsonl.raw.0"
    sha = hashlib.sha256(data).hexdigest()

    assert storepack.candidates(state, offload, storepack.DEFAULT_GLOBS, 7) == [rel]
    before, after = storepack.pack_one(offload, rel, storage.ledger(state, offload))

    assert not seg.exists() and (offload / f"{rel}.gz").exists() and after < before
    assert f"{sha}  {rel}" in (offload / "RETAINED.sha256").read_text()  # the content's hash was put on record before the original went
    loc = storage.locate(rel, state, offload)
    assert (loc.where, loc.encoding, loc.sha256) == ("offload", "gzip", sha)
    assert hashlib.sha256(storage.read_bytes(rel, state, offload)).hexdigest() == sha
    assert list(linklog.read_raw(offload / "links" / "link-1.jsonl.raw")) == recs  # the log's own reader, unchanged, sees every record
    assert storepack.candidates(state, offload, storepack.DEFAULT_GLOBS, 7) == []  # (and a packed file is not packed twice)


def test_a_file_the_state_dir_holds_or_one_that_is_recent_is_left_alone(tmp_path):
    state, offload = tmp_path / "state", tmp_path / "offload"
    for d in (state, offload):
        (d / "links").mkdir(parents=True)
    held, fresh = "links/link-2.jsonl.raw.0", "links/link-3.jsonl.raw.0"
    (offload / held).write_bytes(b"a" * 100)
    (state / held).write_bytes(b"a" * 100)
    (offload / fresh).write_bytes(b"b" * 100)
    _old(offload / held)
    assert storepack.candidates(state, offload, storepack.DEFAULT_GLOBS, 7) == []


def test_a_content_that_disagrees_with_the_ledger_is_not_packed(tmp_path):
    state, offload = tmp_path / "state", tmp_path / "offload"
    (offload / "links").mkdir(parents=True)
    rel = "links/link-4.jsonl.raw.0"
    (offload / rel).write_bytes(b"x" * 1000)
    (offload / "RETAINED.sha256").write_text(f"{'0' * 64}  {rel}\n")
    with pytest.raises(ValueError, match="differs from the ledger"):
        storepack.pack_one(offload, rel, storage.ledger(state, offload))
    assert (offload / rel).exists() and not (offload / f"{rel}.gz").exists()


def test_an_empty_file_is_not_a_candidate(tmp_path):
    state, offload = tmp_path / "state", tmp_path / "offload"
    (offload / "links").mkdir(parents=True)
    empty = offload / "links" / "link-5.jsonl.raw.0"
    empty.write_bytes(b"")
    _old(empty)
    assert storepack.candidates(state, offload, storepack.DEFAULT_GLOBS, 7) == []
