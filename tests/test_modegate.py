"""host/session/modegate.py: the readiness document and its one table of codes (CODES is the source; nothing else is read)."""

import re
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

from host.rules import zeros
from host.session import modegate
from host.contract.modereg import MODES
from tests.livestub import host_stub, live_stub, resting_machine, session_stub


JUDGE = modegate.delivery_fault


@pytest.fixture(autouse=True)
def fresh_delivery(monkeypatch):
    """The rules here are judged apart from this checkout's own delivery measurement (the tests below give it)."""
    monkeypatch.setattr(modegate, "delivery_fault", lambda: None)


def _rep(live):
    return modegate.report(live, modegate.Revisions())


def _live(kind=None) -> Any:  # a duck-typed live: the readiness reads only these attributes
    return live_stub(spec=SimpleNamespace(kind=kind) if kind else None, session=None)


def test_every_code_a_document_carries_is_in_the_table():
    """Each code a readiness document can carry is a key of CODES: the sweep takes each kind, and the states whose rules refuse."""
    seen = set()
    for kind in ("real", "emu", None, "bogus"):
        doc = _rep(_live(kind))
        assert doc["rig"] == "platform"
        for m in doc["modes"].values():
            seen |= {x["code"] for x in m["missing"]}
    snaps = [
        _ready(power="off", lost="no encoder pose", busy=True, camera="dead", tilt_cap=None, planner=False),
        _ready(delivery="delivery.json is stale"),
    ]
    for snap in snaps:
        for mode in MODES:
            seen |= set(_codes(snap, mode))
    assert seen <= set(modegate.CODES), seen - set(modegate.CODES)
    assert {"kind", "power", "pose", "busy", "camera", "tilt_cap", "planner", "delivery"} <= seen, seen
    assert all(c in modegate.CODES for m in MODES.values() for c in m.needs)


@pytest.mark.parametrize("kind", [None, "sim", "bogus"])
def test_an_unknown_or_missing_kind_refuses_every_mode(kind):
    doc = _rep(_live(kind))
    assert doc["kind"] is None and not any(m["ok"] for m in doc["modes"].values())
    assert all([x["code"] for x in m["missing"]] == ["kind"] for m in doc["modes"].values())


def test_p1_rules():
    ok = lambda doc: {n for n, m in doc["modes"].items() if m["ok"]}
    real = _rep(_live("real"))
    assert ok(real) == {"idle"}  # (no session: off)
    assert [x["code"] for x in real["modes"]["balance"]["missing"]] == ["power", "camera", "tilt_cap", "planner"]
    assert set(real["modes"]["balance"]) == {"ok", "tiltCapDeg", "missing"}


# ---- the rules over a snapshot (pure) ----


def _ready(**kw):
    """A real machine that passes every rule for balance, unless `kw` says otherwise."""
    base = dict(kind="real", power="on", tilt_cap=2.4, planner=True, camera="live")
    return modegate.Snapshot(**{**base, **kw})


def _codes(snap, mode):
    return [x["code"] for x in modegate.missing(snap, mode)]


def test_balance_runs_on_a_ready_machine_and_never_without_its_camera():
    for cam in ("live", "idle", "opening"):
        assert _codes(_ready(camera=cam), "balance") == []
    for cam in ("none", "stale", "dead", "slow"):
        assert _codes(_ready(camera=cam), "balance") == ["camera"]
    assert modegate.missing(_ready(camera="none"), "balance")[0]["why"] == "this hub has no camera"


def test_what_refuses_any_motion_refuses_every_mode_that_moves():
    """#2067: readiness said move, stream and script were ok on a machine whose doubted zeros or running script refused them."""
    snap = _ready(zeros="doubted", power="off", lost="no encoder pose", busy=True)
    assert {m: _codes(snap, m) for m in MODES} == {
        m: [] if m == "idle" else ["zeros", "power", "pose", "busy"] for m in MODES
    }
    # a move home is the way out of the doubt: the page must not lock it
    proven = _ready(zeros="doubted", turns_proven=True)
    assert _codes(proven, "move") == [] and _codes(proven, "stream") == ["zeros"]


def test_the_modes_without_a_ball_need_nothing_of_balance():
    """Stream was refused 'camera is none' on the real machine (11-30)."""
    bare = _ready(camera="dead", tilt_cap=None, planner=False)
    assert {m for m in MODES if not _codes(bare, m)} == set(modegate.RUNS)


def test_a_supply_that_is_off_is_named_before_an_enable_that_cannot_be_taken():
    why = {m: modegate.missing(_ready(power="fault", motor=m), "balance")[0]["why"] for m in ("off", "on", None)}
    assert "Motor on" in why["off"] and why["on"] == why[None] == "the machine is fault: Enable it first"


def test_a_dead_camera_says_so():
    assert [x["why"] for x in modegate.missing(_ready(camera="dead"), "balance") if x["code"] == "camera"] == [
        "camera is dead"
    ]
    gone = _ready(camera="dead", camera_why="OSError: camera unplugged")
    assert modegate.missing(gone, "balance")[0]["why"] == "camera is dead: OSError: camera unplugged"


def test_the_view_gives_the_tilt_cap_only_when_ok_and_of_a_mode_that_has_one():
    view = modegate._mode_view(_ready(), "balance")
    assert view["ok"] and view["tiltCapDeg"] == 2.4 and modegate._mode_view(_ready(), "move")["tiltCapDeg"] is None
    bad = modegate._mode_view(_ready(power="off"), "balance")
    assert not bad["ok"] and bad["tiltCapDeg"] is None


def test_the_snapshot_of_a_session_that_is_not_up_refuses_everything():
    live: Any = live_stub(spec=SimpleNamespace(kind="real"), session=None)
    snap = modegate.snapshot(live)
    assert snap.kind == "real" and snap.power == "off"
    assert all(x["code"] for m in _rep(live)["modes"].values() for x in m["missing"])


@pytest.mark.parametrize("kind", ["emu", "real"])
def test_a_stale_delivery_refuses_every_mode_that_moves_in_the_planners_words(monkeypatch, kind):
    """#717: readiness said move was ok while the planner refused every motion."""
    words = "delivery.json is stale (the timing model changed): run `uv run python -m host.session.delivery`"
    monkeypatch.setattr(modegate, "delivery_fault", lambda: words)
    doc = _rep(_live(kind))
    assert {n for n, m in doc["modes"].items() if m["ok"]} == {"idle"}
    for mode in set(MODES) - {"idle"}:
        first = doc["modes"][mode]["missing"][0]
        assert (first["code"], first["why"]) == ("delivery", words)


def test_the_delivery_judge_is_asked_again_only_when_a_file_changed(monkeypatch, tmp_path):
    asked = []

    def judge(path):
        asked.append(path)
        if not path.exists():
            raise RuntimeError("no delivery.json")
        return 0.0

    path = tmp_path / "delivery.json"
    monkeypatch.setattr(modegate.paths, "delivery_json", lambda: path)
    monkeypatch.setattr(modegate, "delivery_check", judge)
    assert [JUDGE(), JUDGE()] == ["no delivery.json"] * 2 and len(asked) == 1
    path.write_text("{}")
    assert [JUDGE(), JUDGE()] == [None] * 2 and len(asked) == 2


def test_the_readiness_says_where_the_zero_came_from_and_moves_its_rev_with_it():
    """No `tier` label: the facts instead (#899): the store rev the zero was written at, its writer and when (host_writes), None when no host wrote it."""
    assert modegate.zero_fact({}) is None and modegate.zero_fact({"host_writes": {"turns": {"rev": 3}}}) is None
    fact = modegate.zero_fact(
        {"host_writes": {"zero": {"rev": 7, "actor": "host:rezero", "at": "2026-12-13T10:00:00"}}}
    )
    assert fact == {"rev": 7, "actor": "host:rezero", "at": "2026-12-13T10:00:00"}
    assert modegate.Snapshot().zero is None and "tier" not in modegate.Snapshot.__dataclass_fields__


def test_doubted_zeros_are_named_before_power_with_the_one_next_step():
    """The zeros refusal (the text Enable gives) is the first blocker a mode names, with the vision calibration as its one next step; a trusted
    zero (None) names nothing. Enable refuses the zeros whatever the power, so `power` alone was the wrong blocker (agentbench round 2)."""
    doubted = zeros.Zeros(zeros.DOUBTED, reason="the legs' reads disagree with the plate's level by 3.1 deg").refusal()
    miss = modegate.missing(_ready(power="off", zeros=doubted), "balance")
    assert [x["code"] for x in miss] == ["zeros", "power"]
    assert miss[0]["why"] == doubted and miss[0]["hint"] == zeros.REMEDIES[zeros.DOUBT][1]
    assert _codes(_ready(zeros=None), "balance") == []


def test_a_stale_level_refuses_balance_only():
    """A level measured through zeros the store has replaced (DEPENDS) refuses Balance, with recalibrate as the fix; no other mode reads it."""
    why = "the IMU calibration (rev 1) is older than the zeros (rev 2 changed zero): measure it again (imurec level) first"
    miss = modegate.missing(_ready(level_stale=why), "balance")
    assert [x["code"] for x in miss] == ["imu_level"]
    assert miss[0]["why"] == why and miss[0]["hint"] is not None and miss[0]["hint"].endswith("cal recalibrate")
    assert _codes(_ready(level_stale=why), "move") == []


def test_the_session_snapshot_reads_the_stored_levels_staleness_and_rereads_it_when_the_file_changes(
    tmp_path, monkeypatch
):
    """Through the snapshot a page reads: the stored section stands until a later zero replaces what it was fitted through,
    and the snapshot says so at once (the history is re-read when the calibration file changes)."""
    from host.cal.calstore import CalStore
    from tests.calfixtures import write_cal_file

    path = write_cal_file(tmp_path, monkeypatch)
    store = CalStore(path)
    store.update("ident:imu", "imu section", lambda d: d.__setitem__("imu", {"level_rad": [0.0, 0.0]}))
    live = live_stub(
        spec=SimpleNamespace(kind="real"),
        session=session_stub(machine=resting_machine(), host=host_stub(mode=None, lost=None)),
    )
    assert modegate.snapshot(live).level_stale is None
    store.update("host:rezero", "zero", lambda d: d.__setitem__("zero", [0.11, -0.02, 0.0, 0.003, 0.0, -0.1]))
    snap = modegate.snapshot(live)
    assert snap.level_stale is not None and "older than the zeros" in snap.level_stale, snap
    assert "imu_level" in _codes(snap, "balance") and "imu_level" not in _codes(snap, "move")


def test_the_page_has_words_for_every_code():
    """A code the page does not know would lock a mode with no reason that helps (the page's NEEDS table, web/control/plan.js)."""
    src = (Path(__file__).resolve().parent.parent / "web/control/plan.js").read_text()
    needs = src.split("const NEEDS = Object.freeze({", 1)[1].split("});", 1)[0]
    assert set(re.findall(r"(\w+): '", needs)) == set(modegate.CODES)
