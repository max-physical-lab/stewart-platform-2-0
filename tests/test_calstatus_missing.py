"""cal.status names the calibration parts the real machine's start needs and the file lacks, what makes each, and what
that blocks (#688). Pure: the store is a stand-in, so no file is read or written."""

from host.calrun import calreads
from host.link import calmodel


class Store:
    """A CalStore stand-in: read() and history() are all status() takes from it."""

    def __init__(self, doc: dict) -> None:
        self.doc = doc

    def read(self) -> dict:
        return self.doc

    def history(self) -> list:
        return []


def full() -> dict:
    """A file with every required part present (the values' shapes, not their meaning: `missing` only asks presence)."""
    return {
        "legmap": list(range(1, calmodel.N + 1)),
        "sign": [1] * calmodel.N,
        "turns": [0] * calmodel.N,
        "zero": [0.0] * calmodel.N,
    }


def test_every_required_part_names_what_makes_it() -> None:
    got = {m["part"]: m["made_by"] for m in calreads.missing({})}
    assert list(got) == ["legmap", "sign", "turns", "zero"]
    assert all(got[p].startswith("hand ") for p in ("legmap", "sign"))
    assert all("cal recalibrate" in got[p] for p in ("turns", "zero"))


def test_a_file_with_every_part_lacks_nothing() -> None:
    assert calreads.missing(full()) == []


def test_an_absent_part_alone_is_named() -> None:
    doc = full()
    del doc["turns"]
    assert calreads.missing(doc) == [{"part": "turns", "made_by": calmodel.FIELDS["turns"]}]


def test_status_says_what_is_missing_and_what_it_blocks(monkeypatch) -> None:
    monkeypatch.setattr(calreads, "store", lambda session=None: Store({}))
    out = calreads.status("real")
    assert [m["part"] for m in out["missing"]] == ["legmap", "sign", "turns", "zero"]
    assert out["blocks"] and "real start refused" in out["blocks"][0]
    assert out["info"] == []


def test_on_the_emulator_the_missing_parts_are_information_not_a_block(monkeypatch) -> None:
    """The emulator starts with an identity file: its missing parts are said as information, never as a refused start (agentbench round 2)."""
    monkeypatch.setattr(calreads, "store", lambda session=None: Store({}))
    out = calreads.status("emu")
    assert [m["part"] for m in out["missing"]] == ["legmap", "sign", "turns", "zero"]
    assert out["blocks"] == []
    assert out["info"] and "identity" in out["info"][0] and "information" in out["info"][0]


def test_status_blocks_nothing_when_complete(monkeypatch) -> None:
    monkeypatch.setattr(calreads, "store", lambda session=None: Store(full()))
    out = calreads.status("real")
    assert out["missing"] == []
    assert out["blocks"] == []
    assert out["info"] == []


def test_a_part_that_is_present_but_empty_is_not_missing() -> None:
    """`missing` asks presence only (the file's validation judges content): an empty list, or a zero, is there."""
    doc = full()
    doc["sign"], doc["turns"] = [], 0
    assert calreads.missing(doc) == []
