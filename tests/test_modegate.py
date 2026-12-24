"""host/session/modegate.py: the readiness document and its one table of codes (CODES is the source; nothing else is read)."""

import re
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

from host.rules import zeros
from host.session import modegate
from host.safety.ladder import Ladder
from host.contract.modereg import MODES
from tests.livestub import live_stub


JUDGE = modegate.delivery_fault


@pytest.fixture(autouse=True)
def fresh_delivery(monkeypatch):
    """The rules here are judged apart from this checkout's own delivery measurement (the tests below give it)."""
    monkeypatch.setattr(modegate, "delivery_fault", lambda: None)


def _rep(live):
    return modegate.report(live, modegate.Revisions())


def _live(kind=None) -> Any:  # a duck-typed live: the readiness reads only these attributes
    return live_stub(spec=SimpleNamespace(kind=kind) if kind else None, stage_max=None, session=None)


def test_every_code_a_document_carries_is_in_the_table(tmp_path):
    """Each code a readiness document can carry is a key of CODES: the sweep takes each kind, and the states whose rules refuse."""
    seen = set()
    for kind in ("real", "emu", None, "bogus"):
        doc = _rep(_live(kind))
        assert doc["rig"] == "platform"
        for m in doc["modes"].values():
            seen |= {x["code"] for x in m["missing"]}
    snaps = [
        _ready(power="off", lost="no encoder pose", busy=True, camera="dead", tilt_cap=None, planner=False),
        _ready(camera="live", stage_max=None),
        _ready(camera="live", stage_max="S1"),
        _ready(camera="live", stage_max="S2", ladder=Ladder(tmp_path / "l.json", "real")),
        _ready(delivery="delivery.json is stale"),
    ]
    for snap in snaps:
        for mode in MODES:
            seen |= set(_codes(snap, mode))
    assert seen <= set(modegate.CODES), seen - set(modegate.CODES)
    assert {"kind", "power", "pose", "busy", "camera", "tilt_cap", "planner", "stage_max", "delivery"} <= seen, seen
    assert all(c in modegate.CODES for m in MODES.values() for c in m.needs)


@pytest.mark.parametrize("kind", [None, "sim", "bogus"])
def test_an_unknown_or_missing_kind_refuses_every_mode(kind):
    doc = _rep(_live(kind))
    assert doc["kind"] is None and not any(m["ok"] for m in doc["modes"].values())
    assert all([x["code"] for x in m["missing"]] == ["kind"] for m in doc["modes"].values())
    assert all(modegate.refusal(doc, mode) for mode in MODES)


def test_every_hint_parses():
    from host.client import cli

    ap = cli.parser()
    for hint in modegate.HINTS.values():
        argv = hint.split()
        assert argv[:5] == ["uv", "run", "python", "-m", "host.client"], hint
        ap.parse_args(argv[5:])


def test_p1_rules():
    ok = lambda doc: {n for n, m in doc["modes"].items() if m["ok"]}
    real = _rep(_live("real"))
    assert ok(real) == set(modegate.RUNS)  # what the real host runs today (Stream since dcc27381)
    assert [x["code"] for x in real["modes"]["balance"]["missing"]] == ["power", "tilt_cap", "planner", "stage_max"]
    assert set(real["modes"]["balance"]) == {"ok", "stage", "scale", "tiltCapDeg", "missing"}
    assert modegate.refusal(real, "idle") is None and "stage_max" in (modegate.refusal(real, "balance") or "")


# ---- the rules over a snapshot (pure) ----


def _ready(**kw):
    """A real machine that passes every rule for S1 (balance, no camera) with stage_max S1, unless `kw` says otherwise."""
    base = dict(kind="real", power="on", tilt_cap=2.4, planner=True, stage_max="S1", sig="abc")
    return modegate.Snapshot(**{**base, **kw})


def _codes(snap, mode):
    return [x["code"] for x in modegate.missing(snap, mode)]


def test_s1_balance_runs_on_a_real_machine_that_is_ready(tmp_path):
    assert _codes(_ready(), "balance") == []


def test_s2_balance_with_a_camera_needs_it_live_and_no_earlier_pass(tmp_path):
    lad = Ladder(tmp_path / "l.json", "real")  # (empty: no stage waits for another's trial, #623)
    assert _codes(_ready(camera="stale", ladder=lad, stage_max="S2"), "balance") == ["camera"]  # (camera set: S2)
    assert _codes(_ready(camera="live", ladder=lad, stage_max="S2"), "balance") == []


def test_stage_max_stops_a_stage_past_the_deploy(tmp_path):
    lad = Ladder(tmp_path / "l.json", "real")
    snap = _ready(camera="live", ladder=lad, stage_max="S1")
    assert [x for x in modegate.missing(snap, "balance") if x["code"] == "stage_max"][0]["why"].startswith("S2 is past")


def test_stream_needs_power_and_a_pose_never_a_camera():
    """Stream (sliders streamed live) does not use the camera: it was refused 'camera is none' on the real machine (11-30). It is
    a mode the real host runs (modegate.RUNS), so like Move it is offered whatever the power: entering it refuses an
    unpowered or lost machine ("Enable it first")."""
    for cam in ("none", "stale", "dead", "live"):
        assert _codes(_ready(camera=cam), "stream") == []
    off = _ready(power="off", lost="no encoder pose")
    assert _codes(off, "stream") == _codes(off, "move") == []


def test_a_lost_pose_power_off_and_busy_refuse_each_by_its_code():
    snap = _ready(power="off", lost="no encoder pose", busy=True)
    assert _codes(snap, "balance") == ["power", "pose", "busy"]


def test_a_supply_that_is_off_is_named_before_an_enable_that_cannot_be_taken():
    why = {m: modegate.missing(_ready(power="fault", motor=m), "balance")[0]["why"] for m in ("off", "on", None)}
    assert "Motor on" in why["off"] and why["on"] == why[None] == "the machine is fault: Enable it first"


def test_a_stalled_camera_refuses_the_camera_modes_and_a_dead_one_says_so():
    assert "camera" in _codes(_ready(camera="stale", stage_max="S2"), "balance")
    assert [
        x["why"] for x in modegate.missing(_ready(camera="dead", stage_max="S2"), "balance") if x["code"] == "camera"
    ] == ["camera is dead"]
    gone = _ready(camera="dead", camera_why="OSError: camera unplugged", stage_max="S2")
    assert modegate.missing(gone, "balance")[0]["why"] == "camera is dead: OSError: camera unplugged"


def test_the_view_gives_stage_and_scale_only_when_ok(tmp_path):
    lad = Ladder(tmp_path / "l.json", "real")
    view = modegate._stage_view(_ready(ladder=lad), "balance", modegate.missing(_ready(ladder=lad), "balance"))
    assert (
        view["ok"] and view["stage"] == "S1" and "tier" not in view and view["scale"] == {"done": 0.0, "allowed": 0.25}
    )
    bad = modegate._stage_view(_ready(power="off"), "balance", modegate.missing(_ready(power="off"), "balance"))
    assert not bad["ok"] and bad["scale"] is None and bad["stage"] == "S1"


def test_the_snapshot_of_a_session_that_is_not_up_refuses_everything():
    live: Any = live_stub(spec=SimpleNamespace(kind="real"), session=None, stage_max=None)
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
    assert words in (modegate.refusal(doc, "move") or "")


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


def test_the_page_has_words_for_every_code():
    """A code the page does not know would lock a mode with no reason that helps (web/control/plain.js NEEDS)."""
    src = (Path(__file__).resolve().parent.parent / "web/control/plain.js").read_text()
    needs = src.split("const NEEDS = Object.freeze({", 1)[1].split("});", 1)[0]
    assert set(re.findall(r"(\w+): '", needs)) == set(modegate.CODES)
