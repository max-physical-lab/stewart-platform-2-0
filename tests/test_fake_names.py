"""A hand-written fake (`SimpleNamespace`) named for a product object carries only names that object has (#993): a field the product renamed
or removed fails here, in the commit that does it. The shared stand-ins are tests/test_stub_conformance.py's; a fake `live` is never written by
hand (live_stub builds the real class, so a field the product adds is there too). Source only: lint's rules stage runs this, on each test file's
fakes as tests/scanfacts.py caches them (parsing all ~800 test files twice was 36 of the stage's ~60 s, 12-14).

A new hand-written stand-in for a role that can be built from the class itself (BUILT) is refused (#1179): a hand-written one lacks whatever
the product starts reading next, and main goes red only when the tests run, after the merge (five times on 12-14). The ones there were are
counted per file and only go down."""

from __future__ import annotations

import ast
from pathlib import Path
from typing import Any

from tests.scanfacts import scan
from tests.test_stub_conformance import class_def, surface_of

ROOT = Path(__file__).resolve().parent.parent
MACHINES = [  # what a served session drives: the protocols and the classes behind them
    ("host/machine/machine.py", "MachineView"),
    ("host/machine/machine.py", "ServedMachine"),
    ("host/machine/realmachine.py", "RealMachine"),
    ("host/emu/cmachine.py", "CMachine"),
    ("host/machine/absent.py", "AbsentMachine"),
]
ROLES = {  # the name a fake is bound or passed as -> the product classes it may stand for
    "session": [("host/served/realsession.py", "Session")],
    "runner": [("host/served/realrun.py", "RealRunner")],
    "host": [("host/session/host.py", "Host")],
    "eng": [("host/cranklevel/rigengine.py", "Engine")],
    "machine": MACHINES,
    "calib": [("host/link/calmodel.py", "Calib")],
}
RECORDS = {"session": {"st"}}  # a test's own records, hung on a fake and read back by the test
BUILT = {  # role -> what builds its stand-in from the product class, so a field the product adds is on it in the same commit
    "session": "tests/livestub.py session_stub",
    "runner": "tests/livestub.py runner_stub",
    "machine": "tests/livestub.py resting_machine",
    "host": "tests/livestub.py host_stub",
    "status": "host/base/linkvocab.py Status(t, q, state=...)",
}
HAND_WRITTEN = {  # file -> the hand-written stand-ins of those roles it still has (2026-12-15: 228 in 110 files)
    "certify_support.py": 1,
    "readiness_fixtures.py": 2,
    "realturn_box.py": 1,
    "test_accel_check.py": 1,
    "test_balance_stamp.py": 1,
    "test_balance_target.py": 2,
    "test_ball_lag.py": 4,
    "test_ball_score.py": 1,
    "test_ballgate.py": 3,
    "test_calcli_writes.py": 1,
    "test_calrecord.py": 2,
    "test_caltrim_snapshot.py": 2,
    "test_caltrim_stale_snapshot.py": 1,
    "test_calverbs_pure.py": 1,
    "test_calwrites.py": 2,
    "test_camd_lazy.py": 2,
    "test_camera_hold.py": 2,
    "test_camtape.py": 1,
    "test_certify_warm.py": 1,
    "test_certify_watch.py": 1,
    "test_clock_latency.py": 2,
    "test_continuity.py": 1,
    "test_crank_install_choke.py": 1,
    "test_crank_trim_freeze.py": 1,
    "test_crankrig_engine.py": 1,
    "test_current_trial.py": 1,
    "test_drive_gate.py": 2,
    "test_drive_label.py": 3,
    "test_drive_needs_machine_on.py": 1,
    "test_emu_stall_deaf.py": 1,
    "test_emurate.py": 2,
    "test_emureset.py": 1,
    "test_emutime.py": 1,
    "test_emuworld.py": 3,
    "test_enable_admission_epoch.py": 2,
    "test_enable_after_stop.py": 2,
    "test_enable_barrier.py": 3,
    "test_follow_verb_path.py": 2,
    "test_follow_window.py": 3,
    "test_fw_flash_settle.py": 6,
    "test_gate_rows.py": 5,
    "test_hold_finish_thread.py": 2,
    "test_imu_stream.py": 1,
    "test_imu_stream_share.py": 5,
    "test_imutape.py": 1,
    "test_judge_lazy.py": 3,
    "test_landed_guard.py": 1,
    "test_lastpose_keeper.py": 2,
    "test_lastpose_rest.py": 3,
    "test_leasing.py": 1,
    "test_machine_link_states.py": 1,
    "test_modectx.py": 3,
    "test_motor_supply_emu.py": 2,
    "test_move_end_verdict.py": 2,
    "test_platform_enable_command_path.py": 3,
    "test_power_dispatch.py": 1,
    "test_power_verb.py": 3,
    "test_powerview.py": 7,
    "test_readhist_clock.py": 2,
    "test_real_move.py": 1,
    "test_real_stop_batch.py": 1,
    "test_real_stop_epoch.py": 1,
    "test_real_stop_modes.py": 1,
    "test_real_stream.py": 3,
    "test_realbuild_companions.py": 1,
    "test_realframe_mode.py": 1,
    "test_realpowerup.py": 3,
    "test_realrecord_attach.py": 1,
    "test_realrecord_short.py": 1,
    "test_realrun_causes.py": 1,
    "test_realrun_cmdstep.py": 1,
    "test_realturn.py": 7,
    "test_realwall.py": 1,
    "test_record_aux.py": 1,
    "test_recorder_columns.py": 1,
    "test_relink_backoff.py": 3,
    "test_replug.py": 1,
    "test_reprobe.py": 1,
    "test_require_on_settle.py": 3,
    "test_restwindow.py": 8,
    "test_rezero_reconcile.py": 1,
    "test_run_health.py": 1,
    "test_run_save_peak.py": 2,
    "test_script_verb.py": 1,
    "test_sense_ball.py": 1,
    "test_session_rec.py": 2,
    "test_session_snapshot.py": 4,
    "test_slipguard.py": 2,
    "test_stop_admission_latency.py": 3,
    "test_stop_install_window.py": 2,
    "test_stop_never_lost.py": 2,
    "test_stop_scenarios.py": 1,
    "test_stop_trim_freeze.py": 3,
    "test_stop_trim_freeze_writes.py": 1,
    "test_stop_zero_consistency.py": 1,
    "test_stream_omega.py": 2,
    "test_stream_verb.py": 1,
    "test_tiltwatch.py": 9,
    "test_trial_finish.py": 2,
    "test_turn_under_drive.py": 4,
    "test_unknown_ball_emu.py": 1,
    "test_vision_stream_guard.py": 1,
    "test_visioncal.py": 3,
    "test_visionzero.py": 1,
    "test_waiting_report.py": 1,
    "test_watch_session_swap.py": 2,
    "test_zero_admission_writers.py": 7,
    "test_zero_commit_guard.py": 3,
    "test_zeros_eval_hook.py": 1,
    "test_zeros_injection.py": 1,
}


def _name(node: ast.expr) -> str:
    return node.id if isinstance(node, ast.Name) else node.attr if isinstance(node, ast.Attribute) else ""


def _bound(node: ast.AST) -> list[tuple[str, ast.expr]]:
    """(name, value) of what one node binds or passes by keyword: `live = …`, `x.session = …`, `host=…`."""
    if isinstance(node, ast.keyword):
        return [(node.arg, node.value)] if node.arg else []
    if isinstance(node, ast.Assign):
        return [(_name(t), node.value) for t in node.targets]
    if isinstance(node, ast.AnnAssign) and node.value is not None:
        return [(_name(node.target), node.value)]
    return []


def _fakes(tree: ast.AST) -> list[tuple[str, ast.Call]]:
    """(role, call) of every `SimpleNamespace(...)` bound to a name or passed as a keyword, and of every Status look-alike."""
    nodes = list(ast.walk(tree))
    found = [
        (role, v)
        for node in nodes
        for role, v in _bound(node)
        if isinstance(v, ast.Call) and _name(v.func) == "SimpleNamespace"
    ]
    calls = (node for node in nodes if isinstance(node, ast.Call) and _name(node.func) == "SimpleNamespace")
    return found + [
        ("status", c) for c in calls if {"state", "q"} <= {k.arg for k in c.keywords}
    ]  # (a Status look-alike, whatever it is called)


def _names(path: str, name: str) -> set[str]:
    """surface_of, and the annotated fields with no default (a dataclass's or a protocol's)."""
    return surface_of(path, name) | {
        n.target.id
        for n in class_def(path, name).body
        if isinstance(n, ast.AnnAssign) and isinstance(n.target, ast.Name)
    }


def _fake_calls(rel: str, tree: ast.Module) -> list[list[Any]]:
    """[role, line, the keyword names] of each fake in one file (`_fakes`): the per-file fact the cache keeps."""
    return [[role, call.lineno, [k.arg for k in call.keywords if k.arg is not None]] for role, call in _fakes(tree)]


def _unknown(fakes: list[list[Any]], surfaces: dict[str, set[str]]) -> list[str]:
    return [
        f"{line} {role}.{k}"
        for role, line, keys in fakes
        if role in surfaces
        for k in keys
        if k not in surfaces[role] | RECORDS.get(role, set())
    ]


def _tests() -> dict[str, list[list[Any]]]:
    files = sorted(p.relative_to(ROOT).as_posix() for p in (ROOT / "tests").glob("*.py"))
    return scan(__file__, files, _fake_calls, data=("MACHINES", "ROLES", "RECORDS"))


def test_a_hand_written_fake_names_only_what_its_class_has() -> None:
    surfaces = {role: set().union(*(_names(*where) for where in classes)) for role, classes in ROLES.items()}
    bad = {name: b for name, fakes in _tests().items() if (b := _unknown(fakes, surfaces))}
    assert not bad, f"the product has no such field or method (renamed or removed): {bad}"


def test_no_live_is_written_by_hand() -> None:
    bad = {
        name: lines
        for name, fakes in _tests().items()
        if (lines := [line for role, line, _ in fakes if role == "live"])
    }
    assert not bad, (
        f"use tests/livestub.py live_stub (the real RealLive: it has what the product reads), file: lines: {bad}"
    )


def _built_by_hand(fakes: list[list[Any]]) -> int:
    return sum(role in BUILT for role, _, _ in fakes)


def test_hand_written_stand_ins_only_go_down() -> None:
    counts = {Path(name).name: n for name, fakes in _tests().items() if (n := _built_by_hand(fakes))}
    more = {f: (n, HAND_WRITTEN.get(f, 0)) for f, n in counts.items() if n > HAND_WRITTEN.get(f, 0)}
    less = {f: (counts.get(f, 0), n) for f, n in HAND_WRITTEN.items() if counts.get(f, 0) < n}
    assert not more, (
        f"a hand-written stand-in does not follow its class: build it from the class ({BUILT}); file: (now, allowed): {more}"
    )
    assert not less, f"lower HAND_WRITTEN (tests/test_fake_names.py) to the new counts, file: (now, allowed): {less}"


def test_a_removed_name_and_a_hand_written_live_are_seen() -> None:
    src = "host = SimpleNamespace(mode=1, gone=2)\nf(session=SimpleNamespace(st=1))\nother = SimpleNamespace(gone=1)\nx.live = SimpleNamespace(a=1)\n"
    fakes = _fake_calls("t.py", ast.parse(src))
    assert _unknown(fakes, {"host": {"mode"}, "session": set()}) == ["1 host.gone"]
    assert [line for role, line, _ in fakes if role == "live"] == [4]
    src = "runner = SimpleNamespace(lock=1)\nf(lambda: SimpleNamespace(state=1, q=2))\neng = SimpleNamespace(q=1)\n"
    assert (
        _built_by_hand(_fake_calls("t.py", ast.parse(src))) == 2
    )  # the runner and the Status look-alike; eng has no builder
