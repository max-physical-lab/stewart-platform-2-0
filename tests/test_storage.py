"""core/storage.py: where a kept record is now, derived from the disks and the ledger; resolve opens it wherever retention moved it."""

from __future__ import annotations

import hashlib
import json
import os
import time

import pytest

from bench import catalog
from core import storage
from host.tapes import mcaptape, tape


def _sha(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _put(root, rel, data=b"x\n"):
    f = root / rel
    f.parent.mkdir(parents=True, exist_ok=True)
    f.write_bytes(data)
    return f


def test_where_is_read_from_the_disks_and_resolve_opens_the_copy_that_is_there(tmp_path):
    state, offload = tmp_path / "state", tmp_path / "offload"
    offload.mkdir()
    _put(state, "tapes/a.tape.mcap", b"a")  # only here
    _put(state, "tapes/b.tape.mcap", b"b")  # here and mirrored
    _put(offload, "tapes/b.tape.mcap", b"b")
    _put(offload, "tapes/c.tape.mcap", b"c")  # retention moved it
    (state / "RETAINED.sha256").write_text(f"{_sha(b'c')}  tapes/c.tape.mcap\n")
    want = {
        "tapes/a.tape.mcap": "local",
        "tapes/b.tape.mcap": "both",
        "tapes/c.tape.mcap": "offload",
        "tapes/none.tape.mcap": "missing",
    }
    assert {rel: storage.locate(rel, state, offload).where for rel in want} == want
    assert storage.resolve("tapes/c.tape.mcap", state, offload) == offload / "tapes/c.tape.mcap"
    assert storage.resolve("tapes/b.tape.mcap", state, offload) == state / "tapes/b.tape.mcap"  # the local file first
    assert storage.locate("tapes/c.tape.mcap", state, offload).sha256 == _sha(b"c")
    with pytest.raises(FileNotFoundError, match="no ledger line names it"):
        storage.resolve("tapes/none.tape.mcap", state, offload)


def test_a_moved_record_with_the_drive_unmounted_says_so_and_names_its_hash(tmp_path):
    state = tmp_path / "state"
    state.mkdir()
    (state / "links").mkdir()
    (state / "links" / "ARCHIVED.sha256").write_text(
        f"{_sha(b'r')}  links/link-1.jsonl.raw.0\n"
    )  # the older ledger name
    assert storage.locate("links/link-1.jsonl.raw.0", state, tmp_path / "gone").where == "offline"
    with pytest.raises(FileNotFoundError, match=f"not mounted.*{_sha(b'r')}|{_sha(b'r')}.*not mounted"):
        storage.resolve("links/link-1.jsonl.raw.0", state, tmp_path / "gone")


def test_a_ledger_that_grew_is_read_again_and_a_path_outside_the_state_dir_is_refused(tmp_path):
    state = tmp_path / "state"
    state.mkdir()
    assert storage.locate("a", state, None).sha256 is None
    (state / "RETAINED.sha256").write_text(f"{_sha(b'a')}  a\n")
    assert storage.locate("a", state, None).sha256 == _sha(b"a")
    for bad in ("/etc/passwd", "../x"):
        with pytest.raises(ValueError, match="relative"):
            storage.locate(bad, state, None)


def test_the_catalog_says_where_each_record_is_and_finds_it_on_the_drive_once_it_left(tmp_path, capsys):
    now = time.time() - 3600
    state, offload = tmp_path / "state", tmp_path / "offload"
    for root, name in ((state, "here-1"), (state, "both-1"), (offload, "both-1"), (offload, "moved-1")):
        folder = root / "tapes"
        folder.mkdir(parents=True, exist_ok=True)
        head = {
            "kind": "header",
            "schema": tape.SCHEMA,
            "git": "abc",
            "fw": 7,
            "machine": "emu",
            "meta": {"mode": "balance"},
        }
        path = mcaptape.write(folder / f"{name}.mcap", [head]).rename(folder / f"{name}.tape.mcap")
        os.utime(path, (now, now))
    sha = _sha((offload / "tapes" / "moved-1.tape.mcap").read_bytes())
    (state / "RETAINED.sha256").write_text(f"{sha}  tapes/moved-1.tape.mcap\n")
    catalog.main(["--root", str(state), "--root", str(offload), "--json"])
    got = {r["name"]: r for r in map(json.loads, capsys.readouterr().out.splitlines())}
    assert {n: r["where"] for n, r in got.items()} == {"here-1": "local", "both-1": "both", "moved-1": "offload"}
    assert got["moved-1"]["rel"] == "tapes/moved-1.tape.mcap" and got["moved-1"]["sha256"] == sha
    assert got["both-1"]["path"].startswith(str(state))  # one row, the local file
