"""core/storage.py: where a kept record is now, derived from the disks and the ledger; resolve opens it wherever retention moved it."""

from __future__ import annotations

import hashlib
import json
import os
import time
from datetime import UTC, datetime

import pytest

from bench import catalog
from core import paths, storage
from host.analysis import linkstall
from host.served.runlocations import RunLocations
from host.tapes import mcaptape, tape

LOG = "links/link-20261214-000000.jsonl"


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


def test_a_record_the_ledger_knows_and_no_disk_holds_says_so_and_names_its_hash(tmp_path):
    """#1905: it said that no ledger line names it, and sent the reader to check an id that was right."""
    state, offload = tmp_path / "state", tmp_path / "offload"
    state.mkdir()
    offload.mkdir()
    (state / "RETAINED.sha256").write_text(f"{_sha(b'c')}  tapes/c.tape.mcap\n")
    assert storage.locate("tapes/c.tape.mcap", state, offload).where == "missing"
    with pytest.raises(FileNotFoundError, match=f"{_sha(b'c')}.*backup") as e:
        storage.resolve("tapes/c.tape.mcap", state, offload)
    assert "check the id" not in str(e.value)


def test_a_record_not_found_is_answered_with_up_to_when_each_copy_read_is_complete(tmp_path):
    """#1926: a record made after the last backup and one that never was got the same words."""
    state, offload = tmp_path / "state", tmp_path / "offload"
    state.mkdir()
    offload.mkdir()

    def said():
        with pytest.raises(FileNotFoundError, match="no ledger line names it") as e:
            storage.resolve("tapes/none.tape.mcap", state, offload)
        return str(e.value)

    assert f"{offload} does not say up to when it is complete" in said() and str(state) not in said()
    (offload / "COMPLETE_TO").write_text("2026-12-24T15:20:35Z\n")
    assert f"{offload}: it is complete to 2026-12-24T15:20:35Z, unknown after" in said()
    (state / "COMPLETE_TO").write_text("2026-12-24T08:20:26Z\n")  # (a state dir restored from a copy)
    assert f"{state}: it is complete to 2026-12-24T08:20:26Z, unknown after" in said()


@pytest.mark.parametrize("text", [None, "", "2026-12-24T15:2", "2026-12-24 15:20:35"])
def test_a_copy_with_no_whole_time_does_not_say_up_to_when_it_is_complete(tmp_path, text):
    if text is not None:
        (tmp_path / "COMPLETE_TO").write_text(text)
    assert storage.complete_to(tmp_path) is None


def test_a_services_part_of_a_copy_is_complete_to_the_copys_time(tmp_path):
    (tmp_path / "sim").mkdir()
    (tmp_path / "COMPLETE_TO").write_text("2026-12-24T15:20:35Z\n")
    assert (
        storage.complete_to(tmp_path / "sim")
        == storage.complete_to(tmp_path)
        == datetime(2026, 12, 24, 15, 20, 35, tzinfo=UTC)
    )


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


@pytest.fixture
def deployed(tmp_path, monkeypatch):
    """(state dir, offload copy) of a deployment like felix's: a table of its own, the drive mounted, a REAL log moved there."""
    state, offload = tmp_path / "deployed", tmp_path / "drive"
    table = json.loads((paths.ROOT / "deploy" / "ops.json").read_text())
    table |= {"state_dir": str(state), "backup": table["backup"] | {"dest": str(offload)}}
    (state / "links").mkdir(parents=True)
    _put(offload, LOG, b"r")
    _put(offload, "RETAINED.sha256", f"{_sha(b'r')}  {LOG}\n".encode())
    monkeypatch.delenv("SP2_BACKUP_DEST", raising=False)
    monkeypatch.setenv("SP2_ENDPOINTS", str(_put(tmp_path, "ops.json", json.dumps(table).encode())))
    paths.endpoints.cache_clear()
    yield state, offload
    paths.endpoints.cache_clear()


def test_the_deployed_state_dir_is_read_with_its_offload_copy_and_sims_with_its_own_part(deployed):
    state, offload = deployed
    assert storage.locate(LOG, state) == storage.Location(LOG, "offload", offload / LOG, _sha(b"r"))
    assert storage.twins(state / "links", state) == [offload / "links"]
    assert storage.twins(offload / "links", state) == [state / "links"]
    assert storage.moved(state / "links", state) == {"link-20261214-000000.jsonl"}
    assert linkstall.logs(state) == [offload / LOG] and RunLocations(state).archive == offload
    sim = state / "sim"
    assert storage.twins(sim / "links", sim) == [] and linkstall.logs(sim) == []  # never REAL's links/
    _put(offload, f"sim/{LOG}", b"s")
    assert linkstall.logs(sim) == [offload / "sim" / LOG] and RunLocations(sim).archive == offload / "sim"


def test_a_root_that_is_not_the_deployed_one_never_reads_the_drive(deployed, tmp_path, monkeypatch, capsys):
    """#1878: on felix every test's temporary root was read together with the real machine's offloaded logs."""
    _, offload = deployed
    scratch = tmp_path / "scratch"
    (scratch / "links").mkdir(parents=True)
    monkeypatch.setenv("SP2_STATE_DIR", str(scratch))
    assert storage.locate(LOG) == storage.Location(LOG, "missing", None, None)
    assert storage.twins(scratch / "links") == [] and storage.moved(scratch / "links") == set()
    assert linkstall.logs(scratch) == [] and RunLocations().archive is None
    catalog.main(["--json"])
    assert capsys.readouterr().out == ""
    monkeypatch.setenv("SP2_BACKUP_DEST", str(offload))  # named by the caller: the copy of the root in use
    assert storage.twins(scratch / "links") == [offload / "links"]
