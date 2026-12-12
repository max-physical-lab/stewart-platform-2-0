"""host/safety/ladder.py: the scale ladder (the values realscripts had), the stage of a mode, the signature, and the evidence store (flock,
atomic rewrite, one machine's runs only). Pure: tmp files, no simulator."""

import dataclasses
import json
import multiprocessing as mp
from datetime import datetime, timezone
from pathlib import Path

import pytest

from core import durable
from host.safety import ladder
from host.safety.ladder import STAGES, Evidence, Ladder, max_scale, signature, stage_of

AT = datetime(2026, 11, 29, 10, 0, tzinfo=timezone.utc)


def ev(stage="S2", scale=0.25, ok=True, machine="real", sig="abc", mode="balance"):
    return Evidence(
        stage=stage,
        mode=mode,
        machine=machine,
        scale=scale,
        secs=20.0,
        ended="done",
        ok=ok,
        checks=[{"name": "x", "value": 1, "limit": "x", "ok": ok}],
        sig=sig,
        at=AT.strftime("%Y-%m-%dT%H:%M:%SZ"),
    )


def test_the_ladder_is_the_one_realscripts_had():
    assert [max_scale(d) for d in (0.0, 0.25, 0.4, 0.64)] == pytest.approx([0.25, 0.4, 0.64, 1.0], abs=1e-6)
    assert ladder.FIRST_SCALE == 0.25 and ladder.RUNG == 1.6


def test_stage_of_a_mode_balance_by_its_camera():
    assert stage_of("balance", False) == "S1" and stage_of("balance", True) == "S2"
    assert stage_of("catch", True) is None and stage_of("rally", True) is None  # (the ball modes past Balance are gone)
    assert stage_of("move", False) is None


def test_signature_is_stable_and_changes_with_what_it_depends_on():
    a = signature({"k": 1}, "rig")
    assert a == signature({"k": 1}, "rig") and len(a) == 16
    assert a != signature({"k": 2}, "rig")


def test_evidence_persists_across_instances_and_graded_stages_need_the_top(tmp_path):
    store = tmp_path / "ladder.json"
    Ladder(store, "real").add(ev(scale=0.25))
    lad = Ladder(store, "real")
    assert lad.done("S2", "abc") == 0.25 and lad.allowed("S2", "abc") == pytest.approx(0.4)
    assert not lad.passed("S2", "abc")
    Ladder(store, "real").add(ev(scale=1.0))
    assert Ladder(store, "real").passed("S2", "abc")
    assert json.loads(store.read_text())["schema"] == "sp2.ladder/1"


def test_a_changed_signature_sees_none_of_the_old_evidence(tmp_path):
    store = tmp_path / "ladder.json"
    Ladder(store, "real").add(ev(scale=1.0, sig="old"))
    lad = Ladder(store, "real")
    assert lad.done("S2", "new") == 0.0 and not lad.passed("S2", "new") and lad.allowed("S2", "new") == pytest.approx(0.25)


def test_emulator_evidence_never_opens_a_real_stage(tmp_path):
    store = tmp_path / "ladder.emu.json"
    Ladder(store, "emu").add(ev(stage="S1", machine="emu"))
    assert Ladder(store, "emu").passed("S1", "abc")
    assert not Ladder(store, "real").passed("S1", "abc")


def test_a_non_graded_stage_passes_on_one_trial_and_runs_at_the_first_rung(tmp_path):
    store = tmp_path / "ladder.json"
    lad = Ladder(store, "real")
    assert not lad.passed("S1", "abc") and lad.allowed("S1", "abc") == 0.25
    lad.add(ev(stage="S1"))
    assert lad.passed("S1", "abc") and lad.allowed("S1", "abc") == 0.25


def test_a_failed_trial_is_kept_and_passes_nothing(tmp_path):
    store = tmp_path / "ladder.json"
    Ladder(store, "real").add(ev(stage="S1", ok=False, mode="balance"))
    assert not Ladder(store, "real").passed("S1", "abc")
    assert len(json.loads(store.read_text())["entries"]) == 1


def test_an_unknown_schema_is_refused(tmp_path):
    store = tmp_path / "ladder.json"
    store.write_text(json.dumps({"schema": "sp2.ladder/9", "entries": []}))
    with pytest.raises(ValueError, match="sp2.ladder/9"):
        Ladder(store, "real").done("S1", "abc")


def _add(store, n):
    lad = Ladder(store, "real")
    for _ in range(n):
        lad.add(ev(stage="S1", mode="balance"))


def test_two_processes_adding_at_once_keep_every_entry(tmp_path):
    store = tmp_path / "ladder.json"
    ctx = mp.get_context("spawn")
    procs = [ctx.Process(target=_add, args=(store, 10)) for _ in range(2)]
    for p in procs:
        p.start()
    for p in procs:
        p.join(60)
        assert p.exitcode == 0
    assert len(json.loads(store.read_text())["entries"]) == 20


def test_stages_are_the_two_of_the_table():
    assert list(STAGES) == ["S1", "S2"]
    assert {n for n, s in STAGES.items() if s.graded} == {"S2"}


def test_evidence_dict_carries_every_field():
    """to_dict is hand-listed: a new Evidence field must reach the evidence file, or it is dropped without a sound."""
    ev = Evidence(
        stage="S1", mode="real", machine="real:dev", scale=0.25, secs=1.0, ended="2026-12-01T00:00:00Z", ok=True, checks=[], sig="s", at="2026-12-01T00:00:00Z"
    )
    assert set(ev.to_dict()) == {f.name for f in dataclasses.fields(Evidence)}


def test_the_store_is_written_through_the_durable_writer_and_reads_back(tmp_path, monkeypatch):
    """Every add goes through core/durable.py's replace_file (fullsync on), and the file it leaves reads back as the same evidence."""
    seen = []
    real = durable.replace_file

    def spy(path, data, **kw):
        seen.append((Path(path), kw.get("fullsync", True)))
        real(path, data, **kw)

    monkeypatch.setattr(durable, "replace_file", spy)
    store = tmp_path / "ladder.json"
    Ladder(store, "real").add(ev(scale=0.25))
    Ladder(store, "real").add(ev(stage="S1"))
    assert seen == [(store, True), (store, True)]
    lad = Ladder(store, "real")
    assert lad.done("S2", "abc") == 0.25 and lad.passed("S1", "abc")
    assert [e["stage"] for e in json.loads(store.read_bytes())["entries"]] == ["S2", "S1"]
    assert sorted(p.name for p in tmp_path.iterdir()) == ["ladder.json", "ladder.json.lock"]  # (no temporary left)


def test_s1_keeps_a_ten_second_trial_as_evidence_and_refuses_a_nine_point_five(tmp_path):
    """The S1 minimum (ladder.S1_MIN_SECS = 10 s) is the shortest trial whose evidence counts: the real planner still runs a 9.5 s
    balance (realmodes.plan), but its judged evidence fails the secs check, so the ladder does not pass S1 on it; a 10 s trial passes.
    The path is the one a finished trial takes: trialmeter.judge, then Ladder.add and passed."""
    from host.served import realmodes
    from host.session import modegate
    from host.safety.trialmeter import Trial, judge

    assert ladder.S1_MIN_SECS == 10.0

    def summary(secs: float) -> ladder.Summary:
        return {
            "ended": "done",
            "tier": "bring-up",
            "secs": secs,
            "dev_mm": 0.5,
            "roll_deg": 0.1,
            "pitch_deg": 0.1,
            "overrun": 0.0,
            "lost": False,
            "seen_frac": 1.0,
            "lost_resets": 0,
            "est_margin_mm": 5.0,
            "off_mm": 5.0,
        }

    snap = modegate.Snapshot(
        kind="real", power="on", tilt_cap=2.4, planner=True, stage_max="S1", sig="abc", camera="none", ladder=Ladder(tmp_path / "l.json", "real")
    )
    assert realmodes.plan(snap, {"mode": "balance", "secs": 9.5}).request.secs == 9.5  # planned and run: the evidence is what counts
    short = judge(Trial(mode="balance", stage="S1", tier="bring-up", scale=0.25, t0=0.0, secs=9.5), summary(9.5), machine="real", sig="abc")
    assert short.ok is False and any(c["name"] == "secs" and not c["ok"] for c in short.checks)
    Ladder(tmp_path / "l.json", "real").add(short)
    assert not Ladder(tmp_path / "l.json", "real").passed("S1", "abc")

    full = judge(Trial(mode="balance", stage="S1", tier="bring-up", scale=0.25, t0=0.0, secs=10.0), summary(10.0), machine="real", sig="abc")
    assert full.ok is True
    Ladder(tmp_path / "l.json", "real").add(full)
    assert Ladder(tmp_path / "l.json", "real").passed("S1", "abc")
