"""The verb registry (#1, #3, #6): a handler per verb row on each machine, one check order for admission (host/session/policy.py admit_common), the
refusal's one shape (host/contract/verbs.py refusal: code, widget, the message without the command's own prefix), the bounds a row declares
(verbs.check, the CLI's and the page's), and the real machine's order (lease re-checked before any handler; a device check before the lease).
The hello rows the playground builds its messages from are pinned to tests/verb_rows.json (the JS fixture)."""

import json
from pathlib import Path

import pytest

from host.calrun import calreads
from host.contract import verbs
from host.machine.absent import AbsentMachine
from host.served import realcmd
from host.session.policy import REAL_POLICY, admit_common
from tests.livestub import session_stub

# the page's rows the JS tests build their messages from: tests/verb_rows.json is their pinned copy (regenerate: uv run python -m tests.test_handler_registry)
ROOT = Path(__file__).resolve().parents[1]


# the pages' rows, one per (type, action), by which machine's row wins a key that differs by rig (calrun.trim: the crank rig needs on)
CRANK_FIRST = (("real", "crank-level"), ("real", "platform"), ("emu", "platform"))  # tests/verb_rows.json
PLATFORM_FIRST = (("real", "platform"), ("emu", "platform"), ("real", "crank-level"))  # tests/verb_rows_platform.json
CRANK_PAGE = (("real", "crank-level"),)  # the crank rig's own page: its hello rows only (the emulator is always the platform rig): tests/verb_rows_crank.json


def page_rows(order=CRANK_FIRST) -> dict:
    """The page's rows: the real machine's (crank-level and platform rigs) and the emulator's (its platform rig), the first of `order` kept."""
    out: dict = {}
    for kind, rig in order:
        for r in verbs.hello_verbs(kind, rig):
            out.setdefault((r["type"], r["action"]), r)
    return out


class Live:
    """The smallest RealLive the admission reads: snapshot() (the (session, spec) pair), an _out sink, no lease (leasing.leads: a session
    without a hub: every page leads). `machine` is the session's: an AbsentMachine while no G474 is plugged in (host/served/realsession.py)."""

    def __init__(self, machine=None):
        self.out, self.lease = [], None
        self.spec = type("S", (), {"kind": "real"})()
        self.session = session_stub(machine=machine if machine is not None else object())

    def snapshot(self):
        return self.session, self.spec

    def _out(self, m):
        self.out.append(m)


def test_every_real_row_has_a_handler_and_admission_names_the_rest():
    missing = [
        v.name
        for v in verbs.on("real")
        if verbs.handler_for(realcmd.REAL_HANDLERS, {"type": v.type, "action": v.action}) is None and v.type not in ("claim", "hold")
    ]  # (the lease gate answers both)
    assert not missing, missing


def test_needs_device_is_a_row_column_and_names_the_movers():
    dev = {v.name for v in verbs.rows() if v.needs_device}
    assert {"power.enable", "mode", "move", "script", "stopScript", "stream", "calrun.trim", "calrun.zero.apply"} <= dev
    assert not {"claim", "cal.status", "readiness.get", "ladder.status", "fw.log"} & dev


def test_bounds_are_declared_once_and_checked_by_the_row():
    trim = verbs.find({"type": "calrun", "action": "trim"})
    assert trim is not None
    assert [(a.name, a.lo, a.hi) for a in trim.args if a.lo is not None] == [("leg", 0.0, 5.0), ("deg", -2.0, 2.0)]
    verbs.check(trim, {"type": "calrun", "action": "trim", "leg": 5, "deg": -2})
    for bad in ({"leg": 6, "deg": 1}, {"leg": 0, "deg": 2.5}, {"leg": 0, "deg": True}):
        with pytest.raises(ValueError, match="calrun.trim"):
            verbs.check(trim, {"type": "calrun", "action": "trim", **bad})
    cur = verbs.find({"type": "calrun", "action": "current"})
    assert cur is not None
    verbs.check(cur, {"type": "calrun", "action": "current", "ma": [100, 3000, 1000, 1000, 1000, 1000]})
    with pytest.raises(ValueError):
        verbs.check(cur, {"type": "calrun", "action": "current", "ma": [100, 3001, 1000, 1000, 1000, 1000]})
    assert [a.default for a in cur.args if a.name == "ma"] == [1000.0]


def test_hello_publishes_the_gate_policy_the_page_derives_its_locks_from():
    """The page's gate (web/control/gate/gate.js) reads each row's policy from hello.verbs: drives, pausedOk, stopNow (lease is already published)."""
    by = {(r["type"], r["action"]): r for r in verbs.hello_verbs("real", "platform")}
    assert by[("stopScript", None)]["stopNow"] is True and by[("stopScript", None)]["pausedOk"] is True
    assert by[("power", "stop")]["drives"] is True and by[("power", "stop")]["lease"] == "free"
    sim = {(r["type"], r["action"]): r for r in verbs.hello_verbs("emu", "platform")}  # the simulated world (sim.*) is the emulator's kind
    assert sim[("sim", "disturb")]["pausedOk"] is False and sim[("sim", "timescale")]["pausedOk"] is True
    assert by[("claim", None)]["drives"] is False


def test_hello_publishes_bounds_and_defaults_and_the_fixture_is_pinned():
    rows = verbs.hello_verbs("real", "crank-level")
    by = {(r["type"], r["action"]): r for r in rows}
    assert by[("calrun", "trim")]["bounds"] == {"leg": [0.0, 5.0], "deg": [-2.0, 2.0]}
    assert by[("calrun", "current")]["defaults"] == {"ma": 1000.0}
    assert by[("calrun", "current")]["bounds"] == {"ma": [100.0, 3000.0]}
    assert "bounds" not in by[("claim", None)]
    pinned = json.loads((ROOT / "tests" / "verb_rows.json").read_text())
    assert {(r["type"], r["action"]): r for r in pinned} == page_rows()
    platform = json.loads((ROOT / "tests" / "verb_rows_platform.json").read_text())
    assert {(r["type"], r["action"]): r for r in platform} == page_rows(PLATFORM_FIRST)
    crank = json.loads((ROOT / "tests" / "verb_rows_crank.json").read_text())
    assert {(r["type"], r["action"]): r for r in crank} == page_rows(CRANK_PAGE)


def test_the_current_default_is_the_bench_value_and_the_firmware_range():
    from host.base import currents
    from host.link import wiremsg

    assert (currents.CURRENT_MIN, currents.CURRENT_MAX) == (wiremsg.CURRENT_MIN, wiremsg.CURRENT_MAX) == (100, 3000)
    assert currents.CURRENT_PAGE_DEFAULT == 1000 and currents.CURRENT_DEFAULT == 3000


def test_one_refusal_shape_with_code_widget_and_no_own_prefix():
    msg = {"type": "power", "action": "reboot", "leg": 2}
    r = verbs.refusal(msg, "power.reboot: the drive is on", 7, "real")
    assert r == {"type": "refused", "to": 7, "re": "power", "action": "reboot", "leg": 2, "message": "the drive is on", "widget": "power.reboot"}
    r = verbs.refusal({"type": "sim", "action": "pause"}, "no_device: x", 3, "emu")
    assert r["code"] == "no_device" and r["message"] == "x" and r["action"] == "pause" and r["re"] == "sim"
    assert verbs.refusal({"type": "stream"}, "stream: moot", None, "emu")["message"] == "moot"


def test_admission_refuses_out_of_bounds_and_not_on_kind_in_one_shape():
    live = Live()
    bad = {"type": "calrun", "action": "trim", "leg": 0, "deg": 9}
    assert admit_common(live, bad, 1, "real", "crank-level", REAL_POLICY) is False
    assert live.out[-1]["re"] == "calrun" and live.out[-1]["message"].startswith("deg -2..2, not 9")
    assert admit_common(Live(AbsentMachine("no_board")), {"type": "mode", "mode": "idle"}, 1, "real", "platform", REAL_POLICY, device=realcmd._device) is False
    gone = Live()
    assert admit_common(gone, {"type": "sim", "action": "pause", "on": True}, 1, "real", "platform", REAL_POLICY) is False
    assert gone.out[-1]["code"] == "not_on_kind"


def test_cal_reads_answer_through_one_reply_shape():
    live = Live()
    calreads.answer(live, 4, {"type": "cal", "action": "status", "id": "x"}, {"rev": 1, "p": Path("a")})
    assert live.out == [{"type": "cal", "action": "status", "to": 4, "id": "x", "ok": True, "data": {"rev": 1, "p": "a"}}]


def test_real_run_rechecks_the_lease_before_any_handler(monkeypatch):
    called = []
    monkeypatch.setitem(realcmd.REAL_HANDLERS, "stopScript", lambda live, page, msg: called.append(page))
    live = type("L", (), {"lease": type("Le", (), {"holder": 9})(), "crank": None, "policy": verbs.policy_for("real")})()
    monkeypatch.setattr(realcmd.leasing, "leads", lambda *a, **k: False)
    with pytest.raises(ValueError, match="no longer leads"):
        realcmd.run(live, 1, {"type": "stopScript"})
    assert called == []
    monkeypatch.setattr(realcmd.leasing, "leads", lambda *a, **k: True)
    realcmd.run(live, 1, {"type": "stopScript"})
    assert called == [1]
    with pytest.raises(ValueError, match="not on the real machine yet"):
        realcmd.run(live, 1, {"type": "claim"})


def test_the_vision_calibration_verbs_route_to_the_one_cal_read_handler():
    """cal.vision / cal.vision.live / cal.vision.measure / cal.vision.still (11-30, 12-01; host/camera/visioncal.py) are rows of the cal type: each dispatches to the calibration
    read handler (calhandlers.read), which hands the vision actions to visioncal; the rows are free, on both machines' real and emu kinds."""
    from host.calrun import calhandlers

    for msg in (
        {"type": "cal", "action": "vision"},
        {"type": "cal", "action": "vision.live", "on": True},
        {"type": "cal", "action": "vision.measure"},
        {"type": "cal", "action": "vision.still", "frames": 24},
    ):
        row = verbs.find(msg)
        assert row is not None and row.lease == "free" and row.kinds >= {"emu", "real"}, msg
        assert verbs.handler_for(realcmd.REAL_HANDLERS, msg) is calhandlers.read, msg


if __name__ == "__main__":
    (ROOT / "tests" / "verb_rows.json").write_text(json.dumps(list(page_rows().values()), indent=2) + "\n")
    (ROOT / "tests" / "verb_rows_platform.json").write_text(json.dumps(list(page_rows(PLATFORM_FIRST).values()), indent=2) + "\n")
    (ROOT / "tests" / "verb_rows_crank.json").write_text(json.dumps(list(page_rows(CRANK_PAGE).values()), indent=2) + "\n")
