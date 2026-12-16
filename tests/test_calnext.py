"""cal.next: host/cal/bringup_steps.next_info is the one answer, the bring-up's CLI prints it, and the host's read gives it over the
calibration file. Pure: a missing file is a fresh bring-up (nothing done), so no write happens."""

import json

from host.cal import bringup_steps
from host.cal.calfile import CalFile


class Done:
    """A CalFile stand-in: next_step() is the only thing next_info reads."""

    def __init__(self, n: str | None) -> None:
        self.n = n

    def next_step(self) -> str | None:
        return self.n


def test_next_info_is_step_title_human_gate() -> None:
    info = bringup_steps.next_info(Done("legmap"))
    assert info is not None
    assert set(info) == {"step", "title", "human", "gate"}
    s = bringup_steps.BY_ID["legmap"]
    assert info == {"step": "legmap", "title": s.title, "human": s.human, "gate": s.gate}


def test_all_done_is_none() -> None:
    assert bringup_steps.next_info(Done(None)) is None


def test_a_fresh_file_starts_at_the_first_step(tmp_path) -> None:
    f = CalFile(tmp_path / "calibration.json", kind="sim")
    info = bringup_steps.next_info(f)
    assert info is not None and info["step"] == bringup_steps.STEPS[0].id
    assert not (tmp_path / "calibration.json").exists(), "reading next writes nothing"


def test_the_cli_prints_the_same_answer(tmp_path, capsys) -> None:
    from ident import bringup

    f = CalFile(tmp_path / "calibration.json", kind="sim")
    assert bringup.next_step(f, as_json=True) == 0
    out: dict = json.loads(capsys.readouterr().out)
    info = bringup_steps.next_info(f)
    assert info is not None
    assert (
        out["next"] == info["step"]
        and out["title"] == info["title"]
        and out["gate"] == info["gate"]
        and out["human"] == info["human"]
    )
    assert set(out) == {"next", "title", "gate", "human", "open"}


def test_the_host_read_answers_over_the_file_it_reads(tmp_path, monkeypatch) -> None:
    from host.calrun import calreads

    monkeypatch.setenv("SP2_CALIBRATION", str(tmp_path / "calibration.json"))
    first = bringup_steps.STEPS[0].id
    got = calreads.read({"action": "next"})
    assert isinstance(got, dict) and got["step"] == first
    got2 = calreads.read({"type": "cal", "action": "next"})
    assert isinstance(got2, dict) and got2["title"] == bringup_steps.BY_ID[first].title


def test_the_whole_list_is_the_bring_up_in_order_with_the_files_status(tmp_path) -> None:
    f = CalFile(tmp_path / "calibration.json", kind="sim")
    rows = bringup_steps.step_list(f)
    assert [r["step"] for r in rows] == [s.id for s in bringup_steps.STEPS]
    assert all(set(r) == {"step", "title", "human", "gate", "status"} for r in rows)
    assert all(r["status"] == "todo" for r in rows), "a fresh file: every step is to do"
    info = bringup_steps.next_info(f)
    assert info is not None and rows[0]["step"] == info["step"]


def test_the_host_read_gives_the_list_with_all(tmp_path, monkeypatch) -> None:
    from host.calrun import calreads

    monkeypatch.setenv("SP2_CALIBRATION", str(tmp_path / "calibration.json"))
    got = calreads.read({"action": "next", "all": True})
    assert isinstance(got, list) and [r["step"] for r in got] == [s.id for s in bringup_steps.STEPS]
    assert isinstance(calreads.read({"action": "next"}), dict), "without all: the one next step, as before"
