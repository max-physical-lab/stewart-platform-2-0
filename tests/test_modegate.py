"""host/modegate.py: the readiness document (08 §4.3) and its one table of codes."""

import re
from pathlib import Path
from types import SimpleNamespace

from host import modegate
from host.modereg import MODES

ROOT = Path(__file__).resolve().parents[1]


def _live(kind=None, rig="platform"):
    return SimpleNamespace(spec=SimpleNamespace(kind=kind) if kind else None, rig_kind=rig)


def test_every_code_is_in_the_table():
    """CODES is 08 §4.3's table (its code column), and every code a document carries is one of them."""
    doc = next(p for p in (ROOT / "docs" / "unify-plan").glob("08-*.md")).read_text()
    table = doc[doc.index("**`missing[].code` 一覽"):]
    table = table[:table.index("\n\n", table.index("| code |"))]
    codes = {c for row in table.splitlines()[2:] for c in re.findall(r"`([a-z_]+)(?::<id>)?`", row.split("|")[1])}
    assert set(modegate.CODES) == codes - {"rig_mismatch", "rig_unstamped"}, codes ^ set(modegate.CODES)
    assert all(c in modegate.CODES for m in MODES.values() for c in m.needs)
    for kind, rig in (("sim", "platform"), ("emu", "platform"), ("real", "platform"), ("real", "crank-level")):
        for m in modegate.report(_live(kind, rig))["modes"].values():
            assert all(x["code"] in modegate.CODES and x["why"] for x in m["missing"])


def test_every_hint_parses():
    from host.client import cli

    ap = cli.parser()
    for hint in modegate.HINTS.values():
        argv = hint.split()
        assert argv[:5] == ["uv", "run", "python", "-m", "host.client"], hint
        ap.parse_args(argv[5:])


def test_p1_rules():
    ok = lambda doc: {n for n, m in doc["modes"].items() if m["ok"]}  # noqa: E731
    sim = modegate.report(_live())
    assert sim["kind"] == "sim" and ok(sim) == set(MODES)
    real = modegate.report(_live("real"))
    assert ok(real) == set(modegate.RUNS)  # what the real host runs today (Stream since dcc27381)
    assert [x["code"] for x in real["modes"]["balance"]["missing"]] == ["power", "tilt_cap", "planner", "stage_max"]
    assert ok(modegate.report(_live("emu", "crank-level"))) == {"idle"}
    assert modegate.report(_live("emu", "crank-level"))["modes"]["move"]["missing"][0]["code"] == "rig"
    assert set(real["modes"]["balance"]) == {"ok", "stage", "tier", "scale", "tiltCapDeg", "missing"}
    assert modegate.refusal(real, "idle") is None and "stage_max" in (modegate.refusal(real, "balance") or "")


# ---- P5.4: the rules over a snapshot (pure) ----
from host.ladder import Evidence, Ladder  # noqa: E402


def _ready(**kw):
    """A real machine that passes every rule for S1 (balance, no camera) with stage_max S1, unless `kw` says otherwise."""
    base = dict(kind="real", power="on", tilt_cap=2.4, planner=True, stage_max="S1", sig="abc")
    return modegate.Snapshot(**{**base, **kw})


def _codes(snap, mode):
    return [x["code"] for x in modegate.missing(snap, mode)]


def test_s1_balance_runs_on_a_real_machine_that_is_ready(tmp_path):
    assert _codes(_ready(), "balance") == []


def test_s2_balance_with_a_camera_needs_it_live_and_the_s1_pass(tmp_path):
    lad = Ladder(tmp_path / "l.json", "real")
    snap = _ready(camera="stale", ladder=lad, stage_max="S2")
    assert _codes(snap, "balance") == ["camera", "ladder"]  # (camera set: S2; S1 has not passed)
    lad.add(Evidence(stage="S1", mode="balance", machine="real", scale=0.25, secs=12.0, ended="done", ok=True, checks=[],
                     sig="abc", at="2026-11-29T00:00:00Z"))
    assert _codes(_ready(camera="live", ladder=lad, stage_max="S2"), "balance") == []


def test_stage_max_stops_a_stage_past_the_deploy(tmp_path):
    lad = Ladder(tmp_path / "l.json", "real")
    snap = _ready(camera="live", ladder=lad, stage_max="S1")
    assert [x for x in modegate.missing(snap, "balance") if x["code"] == "stage_max"][0]["why"].startswith("S2 is past")


def test_stream_needs_power_and_a_pose_never_a_camera():
    """Stream (sliders streamed live) does not use the camera: it was refused 'camera is none' on the real machine (11-30). It is
    a mode the real host runs (modegate.RUNS), so like Move it is offered whatever the power: entering it refuses an
    unpowered or lost machine (host/live.py _set_mode: "Enable it first")."""
    for cam in ("none", "stale", "dead", "live"):
        assert _codes(_ready(camera=cam), "stream") == []
    off = _ready(power="off", lost="no encoder pose")
    assert _codes(off, "stream") == _codes(off, "move") == []


def test_a_lost_pose_power_off_and_busy_refuse_each_by_its_code():
    snap = _ready(power="off", lost="no encoder pose", busy=True)
    assert _codes(snap, "balance") == ["power", "pose", "busy"]


def test_a_stalled_camera_refuses_the_camera_modes_and_a_dead_one_says_so():
    assert "camera" in _codes(_ready(camera="stale", stage_max="S2"), "balance")
    assert [x["why"] for x in modegate.missing(_ready(camera="dead", stage_max="S2"), "balance") if x["code"] == "camera"] == [
        "camera is dead"]


def test_the_view_gives_stage_tier_and_scale_only_when_ok(tmp_path):
    lad = Ladder(tmp_path / "l.json", "real")
    view = modegate._stage_view(_ready(ladder=lad), "balance", modegate.missing(_ready(ladder=lad), "balance"))
    assert view["ok"] and view["stage"] == "S1" and view["tier"] == "bring-up" and view["scale"] == {"done": 0.0, "allowed": 0.25}
    bad = modegate._stage_view(_ready(power="off"), "balance", modegate.missing(_ready(power="off"), "balance"))
    assert not bad["ok"] and bad["scale"] is None and bad["tier"] is None and bad["stage"] == "S1"


def test_the_snapshot_of_a_session_that_is_not_up_refuses_everything():
    live = SimpleNamespace(spec=SimpleNamespace(kind="real"), rig_kind="platform", session=None, stage_max=None)
    snap = modegate.snapshot(live)
    assert snap.kind == "real" and snap.power == "off"
    assert all(x["code"] for m in modegate.report(live)["modes"].values() for x in m["missing"])
