"""bench/catalog.py: a record is found by what it was a run of, from the files alone (#1005)."""

from __future__ import annotations

import json
import os
import time

from bench import catalog
from host.tapes import mcaptape, tape


def _tape(folder, name, machine, git, ended):
    head = {
        "kind": "header",
        "schema": tape.SCHEMA,
        "git": git,
        "fw": 7,
        "machine": machine,
        "label": "trial",
        "meta": {"mode": "balance"},
    }
    folder.mkdir(parents=True, exist_ok=True)
    path = mcaptape.write(folder / f"{name}.mcap", [head])
    path = path.rename(folder / f"{name}.tape.mcap")
    os.utime(path, (ended, ended))
    return path


def test_records_are_found_by_commit_machine_and_the_window_that_made_them(tmp_path, capsys):
    now = time.time() - 3600
    _tape(tmp_path / "tapes", "real-1", "real:sn:1", "deploy/x-abc123", now)
    _tape(tmp_path / "tapes", "emu-1", "emu", "def456", now)
    _tape(tmp_path / "agentbench" / "tour-1" / "tapes", "bench-1", "emu", "def456", now)
    utc = lambda t: time.strftime("%Y-%m-%dT%H:%MZ", time.gmtime(t))
    window = {
        "window": "w1",
        "utc": f"{utc(now - 600)}/{utc(now + 600)}",
        "by": "bench agent",
        "ball": "tennis",
        "purpose": "swap trial",
    }
    (tmp_path / "windows.jsonl").write_text(json.dumps(window) + "\n")
    index = {
        "path": "/elsewhere/agentbench/tour-1",
        "purpose": "grade",
        "who": "agent",
        "ball": "rand:3",
        "task": "tour",
    }
    (tmp_path / "agentbench" / "index.jsonl").write_text(json.dumps(index) + "\n")
    links = tmp_path / "links"
    links.mkdir()
    stamp = time.strftime("%Y%m%d-%H%M%S", time.gmtime(now - 100))  # the hub names its log in UTC
    (links / f"link-{stamp}.jsonl").write_text(
        json.dumps({"kind": "session", "machine": "real:sn:1"}) + "\n" + '{"kind": "torn'
    )
    for n in (0, 2):  # segment 1 is gone: the row says so
        (links / f"link-{stamp}.jsonl.raw.{n}.gz").write_bytes(b"z" * 100)
    os.utime(links / f"link-{stamp}.jsonl", (now, now))
    (tmp_path / "tapes" / "torn.tape.mcap").write_bytes(b"not an mcap")

    def found(*argv):
        catalog.main(["--root", str(tmp_path), "--json", *argv])
        return {r["name"]: r for r in map(json.loads, capsys.readouterr().out.splitlines())}

    every = found()
    assert set(every) == {"real-1", "emu-1", "bench-1", f"link-{stamp}.jsonl", "torn.tape.mcap"}
    assert every["real-1"]["purpose"] == "swap trial" and every["real-1"]["who"] == "bench agent"
    assert every[f"link-{stamp}.jsonl"]["ball"] == "tennis"
    assert every[f"link-{stamp}.jsonl"]["start"] == int(now - 100)
    assert (every[f"link-{stamp}.jsonl"]["segments"], every[f"link-{stamp}.jsonl"]["gaps"]) == (2, 1)
    assert "purpose" not in every["emu-1"]  # a REAL window says nothing about a simulator's run
    assert every["bench-1"]["purpose"] == "grade" and every["bench-1"]["ball"] == "rand:3"
    assert every["torn.tape.mcap"]["error"]
    assert set(found("--commit", "abc123")) == {"real-1"}
    assert set(found("--machine", "emu", "--text", "tour")) == {"bench-1"}
    assert set(found("--fw", "7", "--who", "agent")) == {"real-1", "bench-1"}


def test_a_search_of_a_copy_that_finds_nothing_says_what_the_copy_cannot_know(tmp_path, capsys):
    """#1926: an empty list read as "never happened" of a run made after the last backup."""
    _tape(tmp_path / "tapes", "real-1", "real:sn:1", "abc123", 1798100000.0)  # 2026-12-24T08:13:20Z

    def said(*argv):
        catalog.main(["--root", str(tmp_path), *argv])
        return capsys.readouterr()

    assert "does not say up to when it is complete" in said("--commit", "none").err
    (tmp_path / "COMPLETE_TO").write_text("2026-12-24T08:20:26Z\n")
    never, later = said("--commit", "none").err, said("--since", "2026-12-24T08:21:00+00:00").err
    assert f"not in the copy {tmp_path}: it is complete to 2026-12-24T08:20:26Z, unknown after" in never
    assert f"the copy {tmp_path} does not know: it is complete to 2026-12-24T08:20:26Z" in later
    assert "not in the copy" not in later
    assert "not in the copy" in said("--since", "2026-12-24T08:20:00+00:00").err  # (up to the time there is none)
    found = said("--commit", "abc123")
    assert "real-1" in found.out and found.err == ""
